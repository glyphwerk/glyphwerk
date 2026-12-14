"""Deterministic static Markdown & JSON Wiki exporter from Atlas.

Reads an Atlas SQLite database in read-only mode (plus an optional glossary JSON)
and emits a static multi-page Markdown wiki alongside a machine-readable
``wiki_index.json`` bundle for web frontends.

Safety & copyright hygiene:
  - Never queries or exports ``text.source`` or ``text.target`` dialogue strings.
  - Never reads or bundles ROM bytes, saves, or patches.
  - Emits deterministic file contents and valid relative Markdown links.
"""
from __future__ import annotations

import argparse
import json
import sqlite3
from collections.abc import Sequence
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from glyphwerk.atlas.core import connect
from glyphwerk.glossary import load_glossary, validate_glossary


@dataclass(frozen=True)
class WikiExportResult:
    output_dir: Path
    rom_label: str
    files_written: tuple[str, ...]
    total_texts: int
    covered_texts: int
    maps_count: int
    speakers_count: int
    glossary_terms_count: int


def _md_cell(value: object) -> str:
    """Escape pipes and newlines so arbitrary metadata never breaks Markdown tables."""
    text = str(value)
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\n", " ")
    return text.replace("|", "\\|")


def _select_rom(conn: sqlite3.Connection, rom_label: str | None) -> tuple[int, str, str, str, str, str]:
    """Return ``(rom_id, rom_label, role, project_name, src_lang, dst_lang)``."""
    if rom_label is not None:
        row = conn.execute(
            """
            SELECT r.id, r.label, r.role, p.name, p.source_language, p.target_language
            FROM rom r
            JOIN project p ON p.id = r.project_id
            WHERE r.label = ?
            """,
            (rom_label,),
        ).fetchone()
        if row is None:
            raise ValueError(f"ROM label {rom_label!r} not found in Atlas")
    else:
        row = conn.execute(
            """
            SELECT r.id, r.label, r.role, p.name, p.source_language, p.target_language
            FROM rom r
            JOIN project p ON p.id = r.project_id
            ORDER BY CASE r.role
                WHEN 'release' THEN 0
                WHEN 'candidate' THEN 1
                WHEN 'build' THEN 2
                ELSE 3
            END, r.id DESC
            LIMIT 1
            """
        ).fetchone()
        if row is None:
            raise ValueError("Atlas contains no registered ROMs")
    return int(row[0]), str(row[1]), str(row[2]), str(row[3]), str(row[4]), str(row[5])


def export_wiki(
    atlas_path: str | Path,
    output_dir: str | Path,
    *,
    rom_label: str | None = None,
    glossary: str | Path | dict | Sequence[dict] | None = None,
) -> WikiExportResult:
    """Export a static Markdown + JSON wiki from ``atlas_path`` into ``output_dir``."""
    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    terms: list[dict] = []
    if glossary is not None:
        if isinstance(glossary, (str, Path)):
            terms = load_glossary(glossary)
        elif isinstance(glossary, dict):
            terms = validate_glossary(glossary)
        else:
            terms = validate_glossary({"terms": list(glossary)})

    with closing(connect(atlas_path, readonly=True)) as conn:
        rom_id, resolved_label, rom_role, proj_name, src_lang, dst_lang = _select_rom(conn, rom_label)

        # 1. Text status & category summary (STRICTLY NO source/target columns queried!)
        status_rows = conn.execute(
            """
            SELECT status, machine, COUNT(*)
            FROM text
            WHERE rom_id = ?
            GROUP BY status, machine
            ORDER BY status, machine
            """,
            (rom_id,),
        ).fetchall()

        status_counts: dict[str, int] = {
            "untranslated": 0,
            "fuzzy": 0,
            "translated": 0,
            "reviewed": 0,
            "final": 0,
        }
        ai_drafts = 0
        for st_name, machine_flag, cnt in status_rows:
            status_counts[str(st_name)] = status_counts.get(str(st_name), 0) + int(cnt)
            if int(machine_flag) == 1 and str(st_name) not in ("reviewed", "final"):
                ai_drafts += int(cnt)

        total_texts = sum(status_counts.values())

        covered_row = conn.execute(
            """
            SELECT COUNT(DISTINCT c.address)
            FROM coverage c
            JOIN run r ON r.id = c.run_id
            WHERE r.rom_id = ?
            """,
            (rom_id,),
        ).fetchone()
        covered_texts = int(covered_row[0]) if covered_row else 0

        cat_rows = conn.execute(
            """
            SELECT COALESCE(category, 'uncategorized') AS cat,
                   COUNT(*) AS total,
                   SUM(CASE WHEN status IN ('translated', 'reviewed', 'final') THEN 1 ELSE 0 END) AS localized,
                   SUM(CASE WHEN status IN ('reviewed', 'final') THEN 1 ELSE 0 END) AS human_approved
            FROM text
            WHERE rom_id = ?
            GROUP BY cat
            ORDER BY total DESC, cat ASC
            """,
            (rom_id,),
        ).fetchall()

        # 2. Maps & events
        map_rows = conn.execute(
            """
            SELECT m.id, m.map_key, COALESCE(m.name, '-'), COALESCE(m.width, 0), COALESCE(m.height, 0)
            FROM map m
            WHERE m.rom_id = ?
            ORDER BY COALESCE(m.bank, 0), COALESCE(m.number, 0), m.map_key
            """,
            (rom_id,),
        ).fetchall()

        event_counts_by_map: dict[int, dict[str, int]] = {}
        for mid, ekind, ecnt in conn.execute(
            """
            SELECT e.map_id, e.kind, COUNT(*)
            FROM event e
            JOIN map m ON m.id = e.map_id
            WHERE m.rom_id = ?
            GROUP BY e.map_id, e.kind
            """,
            (rom_id,),
        ).fetchall():
            event_counts_by_map.setdefault(int(mid), {})[str(ekind)] = int(ecnt)

        # 3. Speakers & places from context (never dialogue text!)
        speaker_rows = conn.execute(
            """
            SELECT c.speaker,
                   COALESCE(c.speaker_gender, 'unknown') AS gender,
                   GROUP_CONCAT(DISTINCT COALESCE(c.tone, 'neutral')) AS tones,
                   GROUP_CONCAT(DISTINCT COALESCE(c.place, '-')) AS places,
                   COUNT(DISTINCT c.text_id) AS line_count
            FROM context c
            JOIN text t ON t.id = c.text_id
            WHERE t.rom_id = ? AND c.speaker IS NOT NULL AND TRIM(c.speaker) != ''
            GROUP BY c.speaker, gender
            ORDER BY line_count DESC, c.speaker ASC
            """,
            (rom_id,),
        ).fetchall()

        # 4. Flags & variables
        flagvar_rows = conn.execute(
            """
            SELECT fv.kind,
                   fv.number,
                   COALESCE(fv.name, '-'),
                   COALESCE(fv.note, ''),
                   COUNT(sf.script_id) AS refs
            FROM flagvar fv
            LEFT JOIN script_flagvar sf ON sf.flagvar_id = fv.id
            WHERE fv.rom_id = ?
            GROUP BY fv.id
            ORDER BY fv.kind ASC, fv.number ASC
            """,
            (rom_id,),
        ).fetchall()

        # 5. Playtest / verification runs
        run_rows = conn.execute(
            """
            SELECT r.kind, r.label, r.started_at, COUNT(c.address) AS seen
            FROM run r
            LEFT JOIN coverage c ON c.run_id = r.id
            WHERE r.rom_id = ?
            GROUP BY r.id
            ORDER BY r.id ASC
            """,
            (rom_id,),
        ).fetchall()

    localized_total = status_counts["translated"] + status_counts["reviewed"] + status_counts["final"]
    approved_total = status_counts["reviewed"] + status_counts["final"]
    loc_pct = (100.0 * localized_total / total_texts) if total_texts else 0.0
    cov_pct = (100.0 * covered_texts / total_texts) if total_texts else 0.0

    written: list[str] = []

    def write_page(filename: str, content: str) -> None:
        (out_dir / filename).write_text(content, encoding="utf-8")
        written.append(filename)

    # Page 1: index.md
    nav_links = [
        "- [Maps & Events](maps.md)",
        "- [Characters & Places](characters_and_places.md)",
        "- [Flags & Variables](flags_and_vars.md)",
        "- [Localization & Runtime Coverage](coverage.md)",
    ]
    if terms:
        nav_links.insert(2, "- [Canonical Name Directory (Glossary)](glossary.md)")

    index_md = "\n".join(
        [
            f"# {proj_name} Wiki",
            "",
            f"- **Target ROM:** `{resolved_label}` (*{rom_role}*)",
            f"- **Languages:** `{src_lang}` -> `{dst_lang}`",
            f"- **Total tracked strings:** {total_texts}",
            f"- **Localized strings:** {localized_total} ({loc_pct:.1f}%)",
            f"- **Human-reviewed / final strings:** {approved_total} (open AI drafts: {ai_drafts})",
            f"- **Runtime-verified strings:** {covered_texts} ({cov_pct:.1f}%)",
            "",
            "## Directory",
            "",
            *nav_links,
            "",
        ]
    )
    write_page("index.md", index_md)

    # Page 2: maps.md
    map_lines = [
        f"# Maps & Events ({len(map_rows)})",
        "",
        "Back to [Wiki Home](index.md).",
        "",
        "| Map Key | Name | Size | NPCs | Signs | Triggers | Warps |",
        "|---|---|---|---|---|---|---|",
    ]
    maps_json: list[dict[str, object]] = []
    for mid, mkey, mname, mw, mh in map_rows:
        ec = event_counts_by_map.get(int(mid), {})
        size_str = f"{mw}x{mh}" if (mw and mh) else "-"
        map_lines.append(
            f"| `{_md_cell(mkey)}` | {_md_cell(mname)} | {size_str} | {ec.get('person', 0)} | "
            f"{ec.get('sign', 0)} | {ec.get('trigger', 0)} | {ec.get('warp', 0)} |"
        )
        maps_json.append(
            {
                "map_key": str(mkey),
                "name": str(mname),
                "width": int(mw),
                "height": int(mh),
                "events": ec,
            }
        )
    write_page("maps.md", "\n".join(map_lines) + "\n")

    # Page 3: characters_and_places.md
    spk_lines = [
        f"# Characters & Places ({len(speaker_rows)})",
        "",
        "Back to [Wiki Home](index.md).",
        "",
        "| Speaker | Gender | Register / Tone | Places | Lines |",
        "|---|---|---|---|---|",
    ]
    speakers_json: list[dict[str, object]] = []
    for spk, gender, tones_csv, places_csv, lcnt in speaker_rows:
        tones_sorted = ", ".join(sorted(set(str(tones_csv or "").split(","))))
        places_sorted = ", ".join(sorted(set(str(places_csv or "").split(","))))
        spk_lines.append(
            f"| {_md_cell(spk)} | {_md_cell(gender)} | {_md_cell(tones_sorted)} | "
            f"{_md_cell(places_sorted)} | {int(lcnt)} |"
        )
        speakers_json.append(
            {
                "speaker": str(spk),
                "gender": str(gender),
                "tones": sorted(set(str(tones_csv or "").split(","))),
                "places": sorted(set(str(places_csv or "").split(","))),
                "lines": int(lcnt),
            }
        )
    write_page("characters_and_places.md", "\n".join(spk_lines) + "\n")

    # Page 4: flags_and_vars.md
    fv_lines = [
        f"# Flags & Story Variables ({len(flagvar_rows)})",
        "",
        "Back to [Wiki Home](index.md).",
        "",
        "| Kind | ID | Name | Script Refs | Note |",
        "|---|---|---|---|---|",
    ]
    flagvars_json: list[dict[str, object]] = []
    for fkind, fnum, fname, fnote, frefs in flagvar_rows:
        hex_id = f"0x{int(fnum):04X}"
        fv_lines.append(
            f"| {_md_cell(fkind)} | `{hex_id}` | {_md_cell(fname)} | {int(frefs)} | {_md_cell(fnote)} |"
        )
        flagvars_json.append(
            {
                "kind": str(fkind),
                "id": hex_id,
                "number": int(fnum),
                "name": str(fname),
                "script_refs": int(frefs),
                "note": str(fnote),
            }
        )
    write_page("flags_and_vars.md", "\n".join(fv_lines) + "\n")

    # Page 5: glossary.md (always written deterministically, overwriting any stale file when no glossary is given)
    glossary_json: list[dict[str, object]] = []
    if terms:
        sorted_terms = sorted(terms, key=lambda t: (str(t.get("kind", "term")), str(t["source"]).lower()))
        gl_lines = [
            f"# Canonical Name Directory ({len(sorted_terms)} terms)",
            "",
            "Back to [Wiki Home](index.md).",
            "",
            "| Kind | Source | Target | Categories |",
            "|---|---|---|---|",
        ]
        for t in sorted_terms:
            tkind = str(t.get("kind", "term"))
            cats = ", ".join(t.get("categories", [])) or "-"
            gl_lines.append(
                f"| {_md_cell(tkind)} | {_md_cell(t['source'])} | {_md_cell(t['target'])} | {_md_cell(cats)} |"
            )
            glossary_json.append(
                {
                    "kind": tkind,
                    "source": str(t["source"]),
                    "target": str(t["target"]),
                    "categories": list(t.get("categories", [])),
                }
            )
        write_page("glossary.md", "\n".join(gl_lines) + "\n")
    else:
        write_page(
            "glossary.md",
            "# Canonical Name Directory (0 terms)\n\nBack to [Wiki Home](index.md).\n\nNo glossary supplied.\n",
        )

    # Page 6: coverage.md
    cov_lines = [
        "# Localization & Runtime Coverage",
        "",
        "Back to [Wiki Home](index.md).",
        "",
        "## Status Breakdown",
        "",
        "| Status | Count |",
        "|---|---|",
    ]
    for k in ("final", "reviewed", "translated", "fuzzy", "untranslated"):
        cov_lines.append(f"| `{k}` | {status_counts.get(k, 0)} |")

    cov_lines.extend(
        [
            "",
            "## Category Matrix",
            "",
            "| Category | Total | Localized | Human-Approved |",
            "|---|---|---|---|",
        ]
    )
    categories_json: list[dict[str, object]] = []
    for cat, ctot, cloc, capp in cat_rows:
        cov_lines.append(f"| `{_md_cell(cat)}` | {int(ctot)} | {int(cloc or 0)} | {int(capp or 0)} |")
        categories_json.append(
            {
                "category": str(cat),
                "total": int(ctot),
                "localized": int(cloc or 0),
                "human_approved": int(capp or 0),
            }
        )

    if run_rows:
        cov_lines.extend(
            [
                "",
                "## Verification Runs",
                "",
                "| Kind | Label | Started | Unique Texts Seen |",
                "|---|---|---|---|",
            ]
        )
        for rkind, rlbl, rstart, rseen in run_rows:
            cov_lines.append(f"| `{_md_cell(rkind)}` | {_md_cell(rlbl)} | {_md_cell(rstart)} | {int(rseen)} |")

    write_page("coverage.md", "\n".join(cov_lines) + "\n")

    # Machine-readable bundle: wiki_index.json
    bundle = {
        "project": {
            "name": proj_name,
            "rom_label": resolved_label,
            "rom_role": rom_role,
            "source_language": src_lang,
            "target_language": dst_lang,
        },
        "summary": {
            "total_texts": total_texts,
            "localized_texts": localized_total,
            "human_approved_texts": approved_total,
            "open_ai_drafts": ai_drafts,
            "covered_texts": covered_texts,
            "status_counts": status_counts,
        },
        "categories": categories_json,
        "maps": maps_json,
        "speakers": speakers_json,
        "flags_and_vars": flagvars_json,
        "glossary": glossary_json,
    }
    write_page("wiki_index.json", json.dumps(bundle, ensure_ascii=False, indent=2) + "\n")

    return WikiExportResult(
        output_dir=out_dir,
        rom_label=resolved_label,
        files_written=tuple(written),
        total_texts=total_texts,
        covered_texts=covered_texts,
        maps_count=len(map_rows),
        speakers_count=len(speaker_rows),
        glossary_terms_count=len(glossary_json),
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m glyphwerk.wiki")
    parser.add_argument("atlas", type=Path, help="Path to Atlas SQLite DB")
    parser.add_argument("--out", type=Path, required=True, help="Output directory for generated Wiki")
    parser.add_argument("--rom", default=None, help="Optional ROM label in Atlas")
    parser.add_argument("--glossary", type=Path, default=None, help="Optional glossary JSON")
    args = parser.parse_args(argv)

    res = export_wiki(args.atlas, args.out, rom_label=args.rom, glossary=args.glossary)
    print(
        json.dumps(
            {
                "output_dir": str(res.output_dir),
                "rom_label": res.rom_label,
                "files_written": list(res.files_written),
                "total_texts": res.total_texts,
                "covered_texts": res.covered_texts,
                "maps_count": res.maps_count,
                "speakers_count": res.speakers_count,
                "glossary_terms_count": res.glossary_terms_count,
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
