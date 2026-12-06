"""Tests for runtime text traces and catalog coverage measurement."""
from __future__ import annotations

import json
from pathlib import Path

from glyphwerk.bot import trace as bot_trace
from glyphwerk.codec.pcs import encode


def _write_scan(path: Path, rows: list[tuple[int, int, str]]) -> Path:
    lines = ["# frame\taddr\thex"]
    for frame, addr, text in rows:
        encoded, _bad = encode(text)
        lines.append(f"{frame}\t{addr:08X}\t{encoded.hex().upper()}")
    lines.append(f"# end\t{rows[-1][0] if rows else 0}\t{len(rows)}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def _write_texttrace(path: Path, rows: list[tuple[int, int, int, int, int, str]]) -> Path:
    lines = ["# frame\tbank\tmap\tx\ty\thex"]
    for frame, bank, map_id, x, y, text in rows:
        encoded, _bad = encode(text)
        lines.append(f"{frame}\t{bank}\t{map_id}\t{x}\t{y}\t{encoded.hex().upper()}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def _catalog(entries: list[dict]) -> list[dict]:
    return entries


def test_parse_textscan(tmp_path: Path) -> None:
    path = _write_scan(tmp_path / "scan.tsv", [(3, 0x02021D18, "Hallo Welt")])
    parsed = bot_trace.parse_trace(path)
    assert parsed.format == "textscan"
    assert parsed.strings[0].text == "Hallo Welt"
    assert parsed.strings[0].address == 0x02021D18
    assert parsed.strings[0].location == "0x02021D18"


def test_parse_texttrace(tmp_path: Path) -> None:
    path = _write_texttrace(
        tmp_path / "trace.tsv", [(9, 3, 1, 4, 5, "Guten Tag")]
    )
    parsed = bot_trace.parse_trace(path)
    assert parsed.format == "texttrace"
    assert parsed.strings[0].bank == 3
    assert parsed.strings[0].map_id == 1
    assert parsed.strings[0].location == "bank 3 map 1 (4,5)"


def test_page_inside_one_buffer_counts_entry_once(tmp_path: Path) -> None:
    path = _write_scan(
        tmp_path / "scan.tsv",
        [(1, 0x02021D18, "Hallo!\\pWie geht es dir?\\pBis bald!")],
    )
    entries = _catalog(
        [{"id": "str.1", "source": "x", "target": "Hallo!\\pWie geht es dir?\\pBis bald!", "category": "dialogue"}]
    )
    report = bot_trace.measure_coverage(bot_trace.parse_traces([path]), entries)
    assert [m.entry_id for m in report.covered] == ["str.1"]


def test_short_label_must_be_whole_line(tmp_path: Path) -> None:
    path = _write_scan(
        tmp_path / "scan.tsv",
        [(1, 0x02021D18, "Jawohl"), (2, 0x02021D18, "Ja")],
    )
    entries = _catalog([{"id": "str.1", "source": "Yes", "target": "Ja", "category": "ui"}])
    report = bot_trace.measure_coverage(bot_trace.parse_traces([path]), entries)
    assert [m.entry_id for m in report.covered] == ["str.1"]


def test_no_match_inside_a_longer_word(tmp_path: Path) -> None:
    path = _write_scan(
        tmp_path / "scan.tsv",
        [(1, 0x02021D18, "n Pokémon-Professor.")],
    )
    entries = _catalog(
        [{"id": "str.1", "source": "x", "target": "Professor.", "category": "dialogue"}]
    )
    report = bot_trace.measure_coverage(bot_trace.parse_traces([path]), entries)
    assert report.covered == []


def test_placeholder_is_a_wildcard(tmp_path: Path) -> None:
    path = _write_scan(tmp_path / "scan.tsv", [(1, 0x02021D18, "MARIA hat gewonnen!")])
    entries = _catalog(
        [{"id": "str.1", "source": "x", "target": "[#FD01] hat gewonnen!", "category": "battle"}]
    )
    report = bot_trace.measure_coverage(bot_trace.parse_traces([path]), entries)
    assert [m.entry_id for m in report.covered] == ["str.1"]


def test_source_matches_when_target_differs(tmp_path: Path) -> None:
    path = _write_scan(tmp_path / "scan.tsv", [(1, 0x02021D18, "PRESS START")])
    entries = _catalog(
        [{"id": "str.1", "source": "PRESS START", "target": "DRÜCKE START", "category": "ui"}]
    )
    report = bot_trace.measure_coverage(bot_trace.parse_traces([path]), entries)
    assert [m.entry_id for m in report.covered] == ["str.1"]


def test_report_shape_and_unmatched(tmp_path: Path) -> None:
    path = _write_scan(
        tmp_path / "scan.tsv",
        [(1, 0x02021D18, "Hallo Welt"), (1, 0x02021D90, "Ein neuer Satz")],
    )
    entries = _catalog(
        [
            {"id": "str.1", "source": "x", "target": "Hallo Welt", "category": "dialogue"},
            {"id": "str.2", "source": "x", "target": "Etwas anderes", "category": "battle"},
        ]
    )
    report = bot_trace.measure_coverage(bot_trace.parse_traces([path]), entries)
    data = report.as_dict()
    assert data["entries_covered"] == 1
    assert data["by_category"]["battle"] == {"total": 1, "covered": 0, "percent": 0.0}
    assert [u["text"] for u in data["unmatched"]] == ["Ein neuer Satz"]


def test_cli_coverage(tmp_path: Path) -> None:
    trace_path = _write_scan(tmp_path / "scan.tsv", [(1, 0x02021D18, "Hallo Welt")])
    catalog_path = tmp_path / "catalog.json"
    catalog_path.write_text(
        json.dumps(
            {
                "entries": [
                    {"id": "str.1", "source": "x", "target": "Hallo Welt", "category": "ui"}
                ]
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    out = tmp_path / "coverage.json"
    assert bot_trace.main(
        ["--catalog", str(catalog_path), "--trace", str(trace_path), "--json", str(out)]
    ) == 0
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["entries_covered"] == 1
    assert data["strings_seen"] == 1
