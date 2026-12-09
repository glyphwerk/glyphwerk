"""The asset QA demo must keep showing what it claims: same normal checks, different asset diff."""
from __future__ import annotations

import json
import runpy
from pathlib import Path

DEMO = Path(__file__).resolve().parents[1] / "examples" / "asset_qa_demo" / "run_demo.py"


def _demo() -> dict:
    return runpy.run_path(str(DEMO), run_name="asset_qa_demo")


def test_demo_separates_the_builds(tmp_path, capsys):
    demo = _demo()
    assert demo["main"](["--out", str(tmp_path)]) == 0
    assert "DEMO GREEN" in capsys.readouterr().out

    summary = json.loads((tmp_path / "summary.json").read_text(encoding="utf-8"))
    careful, careless = summary["careful"], summary["careless"]
    # A normal build cannot tell the two apart ...
    assert careful["normal_build"]["ok"] is True
    assert careless["normal_build"]["ok"] is True
    # ... the asset diff can, and it names the badge pointers.
    assert careful["assetdiff_ok"] is True
    assert careful["counts"]["repainted"] == 1
    assert careless["assetdiff_ok"] is False
    assert careless["dropped_sites"] == summary["layout"]["badge_sites"]
    assert summary["badges_decode_after_careless_patch"] is False


def test_the_german_sign_really_outgrows_the_english_slot():
    demo = _demo()
    base, layout = demo["build_base"]()
    german = demo["compress_lz77"](demo["sign"]("SPIELEN"))
    assert len(german) > demo["slot_size"](base, layout.title)


def test_demo_writes_only_synthetic_outputs(tmp_path):
    demo = _demo()
    assert demo["main"](["--out", str(tmp_path)]) == 0
    names = sorted(path.name for path in tmp_path.iterdir())
    assert names == [
        "assetdiff_careful.json", "assetdiff_careless.json", "badges_base.png",
        "base.bin", "careful.bin", "careless.bin", "summary.json",
        "title_de.png", "title_en.png",
    ]
    assert all(len((tmp_path / name).read_bytes()) == 0x10000
               for name in ("base.bin", "careful.bin", "careless.bin"))


def test_demo_is_deterministic(tmp_path):
    demo = _demo()
    first, second = tmp_path / "a", tmp_path / "b"
    assert demo["main"](["--out", str(first)]) == 0
    assert demo["main"](["--out", str(second)]) == 0
    for name in ("careless.bin", "assetdiff_careless.json", "title_de.png"):
        assert (first / name).read_bytes() == (second / name).read_bytes()
