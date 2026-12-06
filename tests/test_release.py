from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from glyphwerk.porter.bps import BpsError, decode_bps, encode_bps
from glyphwerk.release import create_release, patch_header, verify_release

ROOT = Path(__file__).resolve().parent.parent


def base_and_target() -> tuple[bytes, bytes]:
    base = b"0123456789abcdef" * 1_250
    target = bytearray(base)
    target[100:120] = b"a changed sentence!!"
    target[5000:5004] = b"\x00\x01\x02\x03"
    grown = bytes(target) + b"relocated stream" * 50
    return base, grown


def test_bps_roundtrip_in_place_and_grown() -> None:
    base, target = base_and_target()
    patch = encode_bps(base, target)
    assert patch[:4] == b"BPS1"
    assert decode_bps(base, patch) == target
    assert len(patch) < len(target) // 2


def test_bps_rejects_corruption_and_wrong_base() -> None:
    base, target = base_and_target()
    patch = encode_bps(base, target)
    with pytest.raises(BpsError, match="CRC32"):
        decode_bps(base, patch[:-1] + b"\x00")
    with pytest.raises(BpsError, match="size mismatch"):
        decode_bps(base[:-1], patch)
    other = bytes(len(base))
    with pytest.raises(BpsError, match="CRC32"):
        decode_bps(other, patch)


def test_bps_metadata() -> None:
    base, target = base_and_target()
    patch = encode_bps(base, target, metadata=b'{"id":"demo"}')
    assert decode_bps(base, patch) == target


def test_release_writes_patch_and_index(tmp_path: Path) -> None:
    base = bytes(range(256)) * 200
    target = bytearray(base)
    target[900:950] = b"Glyphwerk" * 5
    base_path = tmp_path / "base.gba"
    target_path = tmp_path / "game_de.gba"
    base_path.write_bytes(base)
    target_path.write_bytes(bytes(target))
    out = tmp_path / "releases"

    entry = create_release(base_path, target_path, out, release_id="demo_game", name="Demo Spiel",
                           version="1.0.0", language="de", base_label="Demo (US)", released="2026-12-07")
    assert entry["patch"]["size"] > 0
    assert (out / "demo_game-1.0.0.bps").exists()
    index = json.loads((out / "index.json").read_text(encoding="utf-8"))
    assert [row["id"] for row in index["releases"]] == ["demo_game"]

    result = verify_release(base_path, out / "demo_game-1.0.0.bps", expected_sha256=entry["patched"]["sha256"])
    assert result["ok"]

    header = patch_header(out / "demo_game-1.0.0.bps")
    assert header["source_size"] == len(base)
    assert header["target_size"] == len(target)
    assert json.loads(header["metadata"])["id"] == "demo_game"

    # Re-creating the same release replaces the entry instead of duplicating it.
    create_release(base_path, target_path, out, release_id="demo_game", name="Demo Spiel",
                   version="1.0.0", language="de")
    index = json.loads((out / "index.json").read_text(encoding="utf-8"))
    assert len(index["releases"]) == 1


def test_release_refuses_identical_roms(tmp_path: Path) -> None:
    rom = tmp_path / "same.gba"
    rom.write_bytes(b"same")
    with pytest.raises(ValueError, match="identical"):
        create_release(rom, rom, tmp_path / "out", release_id="x", name="X", version="1")


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_web_patcher_applies_python_encoded_patch(tmp_path: Path) -> None:
    base, target = base_and_target()
    patch = encode_bps(base, target, metadata=b'{"id":"web"}')
    base_path = tmp_path / "base.bin"
    patch_path = tmp_path / "patch.bps"
    target_path = tmp_path / "target.bin"
    base_path.write_bytes(base)
    patch_path.write_bytes(patch)
    target_path.write_bytes(target)
    run = subprocess.run(
        [shutil.which("node"), str(ROOT / "web" / "selftest.mjs"), str(base_path), str(patch_path), str(target_path)],
        capture_output=True, text=True, check=False,
    )
    assert run.returncode == 0, run.stderr
    assert json.loads(run.stdout)["ok"] is True

    # The browser patcher must refuse a different base file as well.
    wrong = tmp_path / "wrong.bin"
    wrong.write_bytes(bytes(len(base)))
    run = subprocess.run(
        [shutil.which("node"), str(ROOT / "web" / "selftest.mjs"), str(wrong), str(patch_path)],
        capture_output=True, text=True, check=False,
    )
    assert run.returncode != 0
    assert "CRC32" in run.stderr or "size mismatch" in run.stderr


def test_cli_release_create_and_verify(tmp_path: Path) -> None:
    base = bytes(range(256)) * 100
    target = base + b"tail"
    base_path = tmp_path / "base.gba"
    target_path = tmp_path / "de.gba"
    base_path.write_bytes(base)
    target_path.write_bytes(target)
    out = tmp_path / "rel"
    cmd = [sys.executable, "-m", "glyphwerk.cli", "release", "create",
           "--base", str(base_path), "--patched", str(target_path), "--out-dir", str(out),
           "--id", "cli_demo", "--name", "CLI Demo"]
    run = subprocess.run(cmd, capture_output=True, text=True, cwd=ROOT, check=False)
    assert run.returncode == 0, run.stderr
    payload = json.loads(run.stdout)
    assert payload["ok"] is True

    verify = subprocess.run([sys.executable, "-m", "glyphwerk.cli", "release", "verify",
                             "--base", str(base_path), "--patch", str(out / "cli_demo-1.0.0.bps"),
                             "--index", str(out / "index.json"), "--id", "cli_demo"],
                            capture_output=True, text=True, cwd=ROOT, check=False)
    assert verify.returncode == 0, verify.stderr
    assert json.loads(verify.stdout)["ok"] is True
