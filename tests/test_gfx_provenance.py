"""Graphics gate: declared, sourced and shown changes only (synthetic data only)."""
import hashlib
import json

import pytest

from glyphwerk.cli import main
from glyphwerk.gates.gfx_provenance import check_provenance
from glyphwerk.gfx import asset as gfx
from glyphwerk.gfx.lz77 import compress_lz77
from glyphwerk.gfx.png import IndexedImage, write_png

SIGN, OTHER, PALETTE, POINTER, FREE = 0x400, 0x500, 0x600, 0x300, 0x900


def sha(data):
    return hashlib.sha256(data).hexdigest()


def make_base():
    rom = bytearray(0x1000)
    rom[SIGN:SIGN + 32] = gfx.encode_tiles(bytes(i % 4 for i in range(64)), 4, 1, 1)
    rom[OTHER:OTHER + 32] = gfx.encode_tiles(bytes((i // 8) % 3 for i in range(64)), 4, 1, 1)
    rom[PALETTE:PALETTE + 32] = bytes(range(32))
    rom[POINTER:POINTER + 4] = (0x08000000 + SIGN).to_bytes(4, "little")
    rom[FREE - 0x20:] = b"\xff" * (len(rom) - FREE + 0x20)
    return bytes(rom)


ASSETS = {"sign": gfx.Asset("sign", SIGN, 4, 1, 1, palette_offset=PALETTE, pointers=(POINTER,)),
          "other": gfx.Asset("other", OTHER, 4, 1, 1, palette_offset=PALETTE)}


def edited(base):
    image = gfx.export_image(base, ASSETS["sign"])
    pixels = bytearray(image.pixels)
    pixels[9] = 3
    return IndexedImage(image.width, image.height, bytes(pixels), image.palette)


def setup(tmp_path, *, candidate=None, **change):
    base = make_base()
    image = edited(base)
    if candidate is None:
        candidate = bytearray(base)
        candidate[SIGN:SIGN + 32] = gfx.encode_tiles(image.pixels, 4, 1, 1)
        candidate = bytes(candidate)
    png, shot = write_png(image), write_png(IndexedImage(4, 4, bytes(16), ((0, 0, 0),)))
    (tmp_path / "art").mkdir()
    (tmp_path / "shots").mkdir()
    (tmp_path / "art" / "sign.png").write_bytes(png)
    (tmp_path / "shots" / "sign.png").write_bytes(shot)
    row = {"asset": "sign", "png": "art/sign.png", "png_sha256": sha(png), "author": "Test Artist",
           "license": "CC0-1.0", "receipt": {"image": "shots/sign.png", "image_sha256": sha(shot)}}
    row.update(change)
    ledger = {"schema_version": 1, "candidate_sha256": sha(candidate), "changes": [row]}
    return base, candidate, ledger


def codes(findings):
    return sorted(f.code for f in findings)


def test_declared_change_with_source_and_screenshot_passes(tmp_path):
    base, candidate, ledger = setup(tmp_path)
    assert check_provenance(base, candidate, ASSETS, ledger, tmp_path) == []


def test_missing_author_license_and_wrong_hashes_are_findings(tmp_path):
    base, candidate, ledger = setup(tmp_path, author=" ", license=None, png_sha256="0" * 64,
                                    receipt={"image": "../outside.png", "image_sha256": "0" * 64})
    assert codes(check_provenance(base, candidate, ASSETS, ledger, tmp_path)) == [
        "missing-provenance", "missing-provenance", "png", "receipt"]


def test_candidate_must_hold_the_declared_pixels_and_palette(tmp_path):
    base = make_base()
    wrong = bytearray(base)
    wrong[SIGN:SIGN + 32] = gfx.encode_tiles(bytes(64), 4, 1, 1)
    wrong[PALETTE] ^= 0xFF
    base, candidate, ledger = setup(tmp_path, candidate=bytes(wrong))
    found = check_provenance(base, candidate, ASSETS, ledger, tmp_path)
    assert codes(found) == ["palette", "pixels", "undeclared-change"]
    assert any(f.asset == "other" and "Palette" in f.message for f in found)


def test_undeclared_graphic_change_and_foreign_candidate_are_caught(tmp_path):
    base, candidate, ledger = setup(tmp_path)
    sneaky = bytearray(candidate)
    sneaky[OTHER] ^= 0x11
    found = check_provenance(base, bytes(sneaky), ASSETS, ledger, tmp_path)
    assert codes(found) == ["candidate-pin", "undeclared-change"]
    assert [f.asset for f in found if f.code == "undeclared-change"] == ["other"]


def test_relocated_block_needs_every_pointer_and_unchanged_entries_are_flagged(tmp_path):
    base = make_base()
    image = edited(base)
    block = gfx.encode_tiles(image.pixels, 4, 1, 1)
    moved = bytearray(base)
    moved[FREE:FREE + 32] = block
    base, candidate, ledger = setup(tmp_path, candidate=bytes(moved), relocated_to=hex(FREE))
    assert codes(check_provenance(base, candidate, ASSETS, ledger, tmp_path)) == ["pointer"]
    moved[POINTER:POINTER + 4] = (0x08000000 + FREE).to_bytes(4, "little")
    ledger["candidate_sha256"] = sha(bytes(moved))
    assert check_provenance(base, bytes(moved), ASSETS, ledger, tmp_path) == []

    same = make_base()
    (tmp_path / "again").mkdir()
    png = write_png(gfx.export_image(same, ASSETS["sign"]))
    (tmp_path / "again" / "sign.png").write_bytes(png)
    ledger = {"schema_version": 1, "candidate_sha256": sha(same), "changes": [
        {**ledger["changes"][0], "png": "again/sign.png", "png_sha256": sha(png), "relocated_to": None}]}
    assert codes(check_provenance(same, same, ASSETS, ledger, tmp_path)) == ["no-change"]


def test_compressed_asset_and_duplicate_or_unknown_entries(tmp_path):
    base = bytearray(make_base())
    packed = compress_lz77(gfx.encode_tiles(bytes(i % 5 for i in range(64)), 4, 1, 1))
    base[0x700:0x700 + len(packed)] = packed
    assets = {**ASSETS, "lz": gfx.Asset("lz", 0x700, 4, 1, 1, "lz77")}
    _, candidate, ledger = setup(tmp_path)
    candidate = bytearray(candidate)
    candidate[0x700:0x700 + len(packed)] = packed
    ledger["candidate_sha256"] = sha(bytes(candidate))
    ledger["changes"] += [dict(ledger["changes"][0]), {"asset": "ghost"}]
    assert codes(check_provenance(bytes(base), bytes(candidate), assets, ledger, tmp_path)) == [
        "duplicate-change", "unknown-asset"]
    with pytest.raises(ValueError, match="schema_version"):
        check_provenance(bytes(base), bytes(candidate), assets, {"changes": []}, tmp_path)


def test_cli_gate(tmp_path, capsys):
    base, candidate, ledger = setup(tmp_path)
    paths = {name: tmp_path / name for name in ("base.gba", "cand.gba", "manifest.json", "ledger.json")}
    paths["base.gba"].write_bytes(base)
    paths["cand.gba"].write_bytes(candidate)
    paths["manifest.json"].write_text(json.dumps({"schema_version": 1, "rom_sha256": sha(base), "assets": [
        {"name": "sign", "offset": hex(SIGN), "bpp": 4, "width_tiles": 1, "height_tiles": 1,
         "palette_offset": hex(PALETTE), "pointers": [hex(POINTER)]},
        {"name": "other", "offset": hex(OTHER), "bpp": 4, "width_tiles": 1, "height_tiles": 1,
         "palette_offset": hex(PALETTE)}]}))
    paths["ledger.json"].write_text(json.dumps(ledger))
    cmd = ["gfx", "check", "--base", str(paths["base.gba"]), "--rom", str(paths["cand.gba"]),
           "--manifest", str(paths["manifest.json"]), "--ledger", str(paths["ledger.json"]),
           "--evidence-dir", str(tmp_path)]
    assert main(cmd) == 0 and json.loads(capsys.readouterr().out)["ok"]
    ledger["changes"][0]["author"] = ""
    paths["ledger.json"].write_text(json.dumps(ledger))
    assert main(cmd) == 1
    assert json.loads(capsys.readouterr().out)["findings"][0]["code"] == "missing-provenance"
    with pytest.raises(SystemExit):
        main(cmd[:-2])
    paths["manifest.json"].write_text(json.dumps({"schema_version": 1, "rom_sha256": "0" * 64, "assets": []}))
    assert main(cmd) == 2  # the manifest belongs to another base ROM
