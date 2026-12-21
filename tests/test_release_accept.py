from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from glyphwerk.porter.bps import encode_bps
from glyphwerk.release import accept_release
from glyphwerk.rom.operations import operations_from_diff

ROOT = Path(__file__).resolve().parent.parent

BASE = bytes((i * 7 + 3) % 251 for i in range(4096))
WRONG = bytes((i * 11 + 5) % 251 for i in range(4096))


def _candidate(*changes: tuple[int, bytes]) -> bytes:
    data = bytearray(BASE)
    for at, new in changes:
        data[at:at + len(new)] = new
    return bytes(data)


def _setup(tmp_path: Path, candidate: bytes, ops_from: bytes | None = None) -> dict[str, Path]:
    """Write base, candidate, an operations file for ``ops_from`` (default: the candidate), patch, wrong base."""
    paths = {name: tmp_path / name for name in ("base.gba", "cand.gba", "ops.json", "ok.bps", "wrong.gba")}
    paths["base.gba"].write_bytes(BASE)
    paths["cand.gba"].write_bytes(candidate)
    ops = operations_from_diff(BASE, ops_from if ops_from is not None else candidate)
    paths["ops.json"].write_text(json.dumps(ops), encoding="utf-8")
    paths["ok.bps"].write_bytes(encode_bps(BASE, candidate))
    paths["wrong.gba"].write_bytes(WRONG)
    return paths


def _accept(p: dict[str, Path], **extra) -> dict:
    return accept_release(p["base.gba"], p["cand.gba"], p["ops.json"],
                          patches=[p["ok.bps"]], wrong_bases=[p["wrong.gba"]], **extra)


GOOD = _candidate((100, b"HELLO"), (2000, b"\x01\x02\x03\x04"))


def test_clean_candidate_is_green(tmp_path: Path) -> None:
    report = _accept(_setup(tmp_path, GOOD))
    assert report["verdict"] == "GREEN"
    assert report["checks"]["operations_match"]["operations"] == 2
    assert report["checks"]["patches"]["patches"][0]["matches_candidate"]


def test_stray_byte_is_red_with_offset(tmp_path: Path) -> None:
    stray = bytearray(GOOD)
    stray[3000] ^= 0xFF
    p = _setup(tmp_path, bytes(stray), ops_from=GOOD)
    report = _accept(p)
    assert report["verdict"] == "RED"
    outside = report["checks"]["changes_inside_operations"]
    assert outside["stray_ranges"] == [{"offset": "0xBB8", "length": 1}]
    assert report["checks"]["operations_match"]["bad_count"] == 0  # every operation itself still agrees


def test_patch_for_wrong_base_is_red(tmp_path: Path) -> None:
    p = _setup(tmp_path, GOOD)
    p["ok.bps"].write_bytes(encode_bps(WRONG, WRONG[:100] + b"HELLO" + WRONG[105:]))
    report = accept_release(p["base.gba"], p["cand.gba"], p["ops.json"], patches=[p["ok.bps"]])
    assert report["verdict"] == "RED"
    assert report["checks"]["patches"]["patches"][0]["error"]


def test_patch_accepting_a_wrong_base_is_red(tmp_path: Path) -> None:
    p = _setup(tmp_path, GOOD)
    # the real base passed off as a "wrong" base is accepted by the patch, which must turn the check RED
    report = accept_release(p["base.gba"], p["cand.gba"], p["ops.json"],
                            patches=[p["ok.bps"]], wrong_bases=[p["base.gba"]])
    assert report["verdict"] == "RED"
    assert report["checks"]["patches"]["patches"][0]["wrong_bases_accepted"] == ["base.gba"]


def test_operation_with_wrong_expected_bytes_is_red(tmp_path: Path) -> None:
    p = _setup(tmp_path, GOOD)
    ops = json.loads(p["ops.json"].read_text(encoding="utf-8"))
    ops["ops"][0]["expected_hex"] = "ff" * (len(ops["ops"][0]["expected_hex"]) // 2)
    p["ops.json"].write_text(json.dumps(ops), encoding="utf-8")
    report = _accept(p)
    assert report["verdict"] == "RED"
    bad = report["checks"]["operations_match"]["bad"]
    assert bad[0]["problems"] == ["expected_vs_base"]


def test_cli_exit_codes_and_json(tmp_path: Path) -> None:
    p = _setup(tmp_path, GOOD)
    out = tmp_path / "report.json"
    cmd = [sys.executable, "-m", "glyphwerk.cli", "release", "accept", "--base", str(p["base.gba"]),
           "--candidate", str(p["cand.gba"]), "--ops", str(p["ops.json"]), "--patch", str(p["ok.bps"]),
           "--wrong-base", str(p["wrong.gba"]), "--json", str(out)]
    run = subprocess.run(cmd, capture_output=True, text=True, cwd=ROOT, check=False)
    assert run.returncode == 0, run.stderr
    assert "GREEN" in run.stdout
    assert json.loads(out.read_text(encoding="utf-8"))["verdict"] == "GREEN"
    p["cand.gba"].write_bytes(_candidate((100, b"HELLO")))  # now ops and patch disagree with it
    run = subprocess.run(cmd, capture_output=True, text=True, cwd=ROOT, check=False)
    assert run.returncode == 1
    assert "RED" in run.stdout


def test_no_patch_marks_check_three_skipped_with_explicit_verdict_basis(tmp_path: Path) -> None:
    p = _setup(tmp_path, GOOD)
    report = accept_release(p["base.gba"], p["cand.gba"], p["ops.json"])
    assert report["verdict"] == "GREEN"
    assert report["ok"] is True
    assert report["verdict_basis"] == ["changes_inside_operations", "operations_match"]
    patches = report["checks"]["patches"]
    assert patches["skipped"] is True
    assert patches["status"] == "skipped"
    assert patches["ok"] is None

    cmd = [sys.executable, "-m", "glyphwerk.cli", "release", "accept", "--base", str(p["base.gba"]),
           "--candidate", str(p["cand.gba"]), "--ops", str(p["ops.json"])]
    run = subprocess.run(cmd, capture_output=True, text=True, cwd=ROOT, check=False)
    assert run.returncode == 0, run.stderr
    assert "SKIPPED patches" in run.stdout
    assert "from changes_inside_operations, operations_match" in run.stdout

    # Failing check 1 still yields RED when patches are skipped.
    stray = bytearray(GOOD)
    stray[3000] ^= 0xFF
    p["cand.gba"].write_bytes(bytes(stray))
    red = accept_release(p["base.gba"], p["cand.gba"], p["ops.json"])
    assert red["verdict"] == "RED"
    assert red["verdict_basis"] == ["changes_inside_operations", "operations_match"]
    assert red["checks"]["patches"]["skipped"] is True


def test_length_mismatch_reports_added_and_removed_tail(tmp_path: Path) -> None:
    grown = GOOD + b"\xAA" * 16
    p = _setup(tmp_path, grown, ops_from=GOOD)
    report = _accept(p)
    assert report["verdict"] == "RED"
    outside = report["checks"]["changes_inside_operations"]
    assert outside["ok"] is False
    assert outside["tail"] == {"kind": "added", "offset": f"0x{len(BASE):X}", "length": 16}

    cmd = [sys.executable, "-m", "glyphwerk.cli", "release", "accept", "--base", str(p["base.gba"]),
           "--candidate", str(p["cand.gba"]), "--ops", str(p["ops.json"]), "--patch", str(p["ok.bps"])]
    run = subprocess.run(cmd, capture_output=True, text=True, cwd=ROOT, check=False)
    assert run.returncode == 1
    assert f"tail added: 0x{len(BASE):X} (+16 bytes)" in run.stdout

    shorter = GOOD[:-12]
    short_dir = tmp_path / "short"
    short_dir.mkdir()
    p_short = _setup(short_dir, shorter, ops_from=GOOD)
    short_report = _accept(p_short)
    assert short_report["verdict"] == "RED"
    assert short_report["checks"]["changes_inside_operations"]["tail"] == {
        "kind": "removed",
        "offset": f"0x{len(shorter):X}",
        "length": 12,
    }
