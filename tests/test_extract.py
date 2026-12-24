"""Text extraction: pointer inversion, strict PCS validation, dedupe and CLI."""
from __future__ import annotations

import hashlib
import json
import struct

import pytest

from glyphwerk import extract, l10n
from glyphwerk.cli import main
from glyphwerk.codec.pcs import encode

ROM_BASE = 0x08000000


def _put_string(rom: bytearray, offset: int, text: str) -> int:
    raw, bad = encode(text, terminate=True)
    assert not bad
    rom[offset : offset + len(raw)] = raw
    return len(raw)


def _put_pointer(rom: bytearray, site: int, target: int) -> None:
    struct.pack_into("<I", rom, site, ROM_BASE + target)


def test_extracts_pointer_strings_with_sites(synthetic_rom):
    synthetic_rom.rom[0x2FFF] = 0xFF  # terminator before the first text block
    result = extract.extract_rom(synthetic_rom.rom)

    entries = {entry["id"]: entry for entry in result.catalog["entries"]}
    dialog = entries["str.3100"]
    assert dialog["source"] == "Hello [#FD01]!"
    assert dialog["target"] == ""
    assert dialog["max_bytes"] == len(encode("Hello [#FD01]!", terminate=True)[0])
    assert dialog["pointer_sites"] >= 2
    kinds = {site["kind"] for site in result.manifest["entries"][
        [e["id"] for e in result.manifest["entries"]].index("str.3100")]["sites"]}
    assert {"aligned", "xse_loadpointer"} <= kinds
    assert entries["str.3000"]["source"] == "Go back now"
    assert result.accepted >= 2
    assert result.duplicates == 0
    l10n.validate_catalog(result.catalog)


def test_dedupes_identical_text_and_keeps_every_site():
    rom = bytearray(0x1000)
    rom[0x1FF] = 0xFF
    _put_string(rom, 0x200, "Same text")
    _put_string(rom, 0x300, "Same text")
    _put_pointer(rom, 0x400, 0x200)
    _put_pointer(rom, 0x404, 0x300)
    rom[0x500:0x502] = b"\x0F\x00"
    _put_pointer(rom, 0x502, 0x300)

    result = extract.extract_rom(rom)

    assert result.accepted == 2
    assert result.duplicates == 1
    assert len(result.catalog["entries"]) == 1
    entry = result.catalog["entries"][0]
    assert entry["id"] == "str.200"
    assert entry["source"] == "Same text"
    assert entry["pointer_sites"] == 3
    manifest = result.manifest["entries"][0]
    assert manifest["offset"] == 0x200
    assert len(manifest["sites"]) == 3
    assert {site["offset"] for site in manifest["sites"]} == {0x400, 0x404, 0x502}
    # Each site names the copy its word points at, not the merged entry offset.
    assert {site["offset"]: site["target"] for site in manifest["sites"]} == {0x400: 0x200, 0x404: 0x300,
                                                                            0x502: 0x300}


def test_strict_pcs_rejects_binary_and_incomplete_runs():
    good, _ = encode("Hello", terminate=True)
    assert extract.read_strict_pcs(good, 0) == ("Hello", len(good))
    assert extract.read_strict_pcs(good[:-1], 0) is None
    letters, _ = encode("ABC")
    assert extract.read_strict_pcs(b"\x30" + letters + b"\xFF", 0) is None
    assert extract.read_strict_pcs(encode("12", terminate=True)[0], 0) is None
    assert extract.read_strict_pcs(b"\xFE" * 10 + letters + b"\xFF", 0) is None
    assert extract.read_strict_pcs(b"\xFC\x7F" + letters + b"\xFF", 0) is None
    assert extract.read_strict_pcs(b"\xFD\x01" + letters + b"\xFF", 0) == ("[#FD01]ABC", 2 + len(letters) + 1)
    assert extract.read_strict_pcs(b"\xFC\x01\x04" + letters + b"\xFF", 0) == (
        "[#FC0104]ABC", 3 + len(letters) + 1)


def test_strict_pcs_accepts_the_pkmn_ligature_but_not_a_lone_0x53():
    sentence, _ = encode("Do what with this \\pk\\mn?", terminate=True)
    assert extract.read_strict_pcs(sentence, 0) == ("Do what with this \\pk\\mn?", len(sentence))
    letters, _ = encode("ABC")
    # A lone 0x53 outside the ligature stays an unknown byte and is rejected.
    assert extract.read_strict_pcs(b"\x53" + letters + b"\xFF", 0) is None
    assert extract.read_strict_pcs(letters[:1] + b"\x53" + letters + b"\xFF", 0) is None


def test_boundary_check_skips_targets_inside_another_string():
    rom = bytearray(0x1000)
    rom[0x1FF] = 0xFF
    _put_string(rom, 0x200, "AHello")
    _put_string(rom, 0x300, "Valid line")
    _put_pointer(rom, 0x400, 0x201)  # inside "AHello"
    _put_pointer(rom, 0x404, 0x300)

    result = extract.extract_rom(rom)

    assert [entry["source"] for entry in result.catalog["entries"]] == ["Valid line"]
    assert result.rejected_boundary == 1


def test_pointer_kind_and_offset_filters(synthetic_rom):
    synthetic_rom.rom[0x2FFF] = 0xFF
    xse_only = extract.extract_rom(synthetic_rom.rom, pointer_kinds=("xse_loadpointer",))
    ids = {entry["id"] for entry in xse_only.catalog["entries"]}
    assert "str.3100" in ids
    assert "str.3000" not in ids

    above = extract.extract_rom(synthetic_rom.rom, min_offset=0x3001)
    ids = {entry["id"] for entry in above.catalog["entries"]}
    assert "str.3100" in ids
    assert "str.3000" not in ids


def test_extract_argument_validation(synthetic_rom):
    with pytest.raises(ValueError, match="min_core_share"):
        extract.extract_rom(synthetic_rom.rom, min_core_share=1.5)
    with pytest.raises(ValueError, match="pointer kinds"):
        extract.extract_rom(synthetic_rom.rom, pointer_kinds=("nope",))
    with pytest.raises(ValueError, match="At least one"):
        extract.extract_rom(synthetic_rom.rom, pointer_kinds=())
    with pytest.raises(ValueError, match="min_offset"):
        extract.extract_rom(synthetic_rom.rom, min_offset=0x10000)


def test_cli_writes_catalog_and_manifest(tmp_path, synthetic_rom):
    rom_path = tmp_path / "synthetic.gba"
    rom = bytearray(synthetic_rom.rom)
    rom[0x2FFF] = 0xFF
    rom_path.write_bytes(rom)
    out, manifest = tmp_path / "catalog.json", tmp_path / "manifest.json"

    assert main(["extract", str(rom_path), "--out", str(out), "--manifest", str(manifest),
                 "--min-offset", "0x3000", "--language", "de"]) == 0

    catalog = json.loads(out.read_text(encoding="utf-8"))
    l10n.validate_catalog(catalog)
    assert catalog["language"] == "de"
    assert {entry["id"] for entry in catalog["entries"]} == {"str.3000", "str.3100"}
    data = json.loads(manifest.read_text(encoding="utf-8"))
    assert data["rom_sha256"] == hashlib.sha256(rom).hexdigest()
    assert data["pointer_targets"] > 0


def test_cli_creates_missing_output_directories(tmp_path, synthetic_rom):
    """A fresh --out directory must not fail after the ROM was parsed."""
    rom_path = tmp_path / "synthetic.gba"
    rom = bytearray(synthetic_rom.rom)
    rom[0x2FFF] = 0xFF
    rom_path.write_bytes(rom)
    out = tmp_path / "fresh" / "nested" / "catalog.json"
    manifest = tmp_path / "fresh" / "nested" / "manifest.json"

    assert main(["extract", str(rom_path), "--out", str(out), "--manifest", str(manifest),
                 "--min-offset", "0x3000"]) == 0

    assert json.loads(out.read_text(encoding="utf-8"))["entries"]
    assert json.loads(manifest.read_text(encoding="utf-8"))["pointer_targets"] > 0


def test_slot_budget_claims_zero_padding_up_to_next_string():
    rom = bytearray(0x1000)
    rom[0x1FF] = 0xFF
    _put_string(rom, 0x200, "Alpha")   # 6 bytes, ends 0x206
    _put_string(rom, 0x20A, "Beta")    # 5 bytes, ends 0x20F
    _put_string(rom, 0x20F, "Gamma")   # adjacent to Beta
    _put_pointer(rom, 0x400, 0x200)
    _put_pointer(rom, 0x404, 0x20A)
    _put_pointer(rom, 0x408, 0x20F)

    source = {entry["source"]: entry for entry in extract.extract_rom(rom).catalog["entries"]}
    assert source["Alpha"]["max_bytes"] == 6
    assert source["Beta"]["max_bytes"] == 5

    slots = {entry["source"]: entry for entry in
             extract.extract_rom(rom, budget="slot").catalog["entries"]}
    assert slots["Alpha"]["max_bytes"] == 0x20A - 0x200
    assert slots["Beta"]["max_bytes"] == 0x20F - 0x20A  # no zero gap, no growth
    assert slots["Gamma"]["max_bytes"] == 6

    capped = {entry["source"]: entry for entry in
              extract.extract_rom(rom, budget="slot", slot_cap=8).catalog["entries"]}
    assert capped["Alpha"]["max_bytes"] == 8


def test_slot_budget_requires_a_pure_zero_gap():
    strings = [
        extract.ExtractedString(offset=0x200, byte_length=6, text="Alpha", sites=()),
        extract.ExtractedString(offset=0x20A, byte_length=5, text="Beta", sites=()),
    ]
    rom = bytearray(0x1000)
    rom[0x20A:0x20F] = encode("Beta", terminate=True)[0]
    assert [s.inplace_budget for s in extract.slot_budgets(rom, strings)] == [10, 5]
    rom[0x208:0x20A] = b"\xFC\x7F"  # unknown control code: not a string start
    assert [s.inplace_budget for s in extract.slot_budgets(rom, strings)] == [6, 5]


def test_slot_budget_stops_at_an_unreferenced_table_entry():
    rom = bytearray(0x1000)
    rom[0x1FF] = 0xFF
    _put_string(rom, 0x200, "Alpha")
    _put_string(rom, 0x208, "Mid")   # valid string, no pointer of its own
    _put_string(rom, 0x212, "Beta")
    _put_pointer(rom, 0x400, 0x200)

    entries = {entry["source"]: entry for entry in
               extract.extract_rom(rom, budget="slot").catalog["entries"]}
    assert entries["Alpha"]["max_bytes"] == 0x208 - 0x200


def test_budget_argument_validation(synthetic_rom):
    with pytest.raises(ValueError, match="budget"):
        extract.extract_rom(synthetic_rom.rom, budget="big")
    with pytest.raises(ValueError, match="slot_cap"):
        extract.extract_rom(synthetic_rom.rom, budget="slot", slot_cap=1)


def test_inner_starts_are_skipped_by_default():
    rom = bytearray(0x1000)
    rom[0x1FF] = 0xFF
    _put_string(rom, 0x200, "Full line")
    _put_pointer(rom, 0x400, 0x200)
    _put_pointer(rom, 0x404, 0x205)  # "line" starts after the space

    assert extract.has_clean_start(rom, 0x200) is True
    assert extract.has_clean_start(rom, 0x205) is False

    result = extract.extract_rom(rom)
    assert [entry["source"] for entry in result.catalog["entries"]] == ["Full line"]
    assert result.rejected_boundary == 1

    inner = extract.extract_rom(rom, allow_inner=True)
    assert {entry["source"] for entry in inner.catalog["entries"]} == {"Full line", "line"}
    assert inner.inner_starts == 1


def test_a_message_right_after_bytecode_is_extracted():
    """A script operand before a message is not proof of a sentence fragment.

    Hacks often keep field prompts directly behind the operand of the script
    command that shows them. 0x02 is both an operand and the letter "Á", so the
    old boundary check dropped the message. An XSE site, a sentence-like start
    and no longer accepted string covering the target identify it safely.
    """
    rom = bytearray(0x1000)
    rom[0x1FF] = 0x02  # operand of a preceding script command
    _put_string(rom, 0x200, "Sample prompt")
    rom[0x400] = 0x67  # xse_msgbox
    _put_pointer(rom, 0x401, 0x200)

    assert extract.has_clean_start(rom, 0x200) is False
    result = extract.extract_rom(rom)
    assert [entry["source"] for entry in result.catalog["entries"]] == ["Sample prompt"]
    assert result.inner_starts == 1
    assert result.rejected_boundary == 0


def test_an_xse_pointer_into_a_sentence_tail_is_still_rejected():
    """The longer message may have no pointer of its own and still cover the tail."""
    rom = bytearray(0x1000)
    rom[0x1FF] = 0xFF
    _put_string(rom, 0x200, "Say Hello there")
    rom[0x400] = 0x67  # xse_msgbox
    _put_pointer(rom, 0x401, 0x204)  # tail "Hello there"

    assert extract.has_clean_start(rom, 0x204) is False
    result = extract.extract_rom(rom)
    assert result.catalog["entries"] == []
    assert result.rejected_boundary == 1


def test_a_data_pointer_into_text_is_still_a_boundary_rejection():
    """Only XSE sites may start behind bytecode; aligned words stay suspicious."""
    rom = bytearray(0x1000)
    rom[0x1FF] = 0x02
    _put_string(rom, 0x200, "Sample prompt")
    _put_pointer(rom, 0x400, 0x200)

    result = extract.extract_rom(rom)
    assert result.catalog["entries"] == []
    assert result.rejected_boundary == 1


def test_a_plausible_string_over_max_bytes_is_counted_apart_from_noise():
    """A long dialogue must not vanish inside ``rejected_invalid``.

    The Radical Red Union Room tutorial is 543 bytes of clean PCS, so the
    default 512-byte window cut it off and the summary lumped it in with real
    binary noise. The counter says "there is text here, raise --max-bytes".
    """
    rom = bytearray(0x8000)
    rom[0x2FFF] = 0xFF
    text = "word " * 120
    raw, bad = encode(text, terminate=True)
    assert not bad and len(raw) > 512
    rom[0x3000:0x3000 + len(raw)] = raw
    _put_pointer(rom, 0x2000, 0x3000)
    rom[0x3FFE] = 0xFF

    short = extract.extract_rom(rom, max_bytes=512)
    assert short.catalog["entries"] == []
    assert short.rejected_too_long == 1
    assert short.rejected_invalid == 1
    assert short.summary()["rejected_too_long"] == 1

    long = extract.extract_rom(rom, max_bytes=1024)
    assert [entry["source"] for entry in long.catalog["entries"]] == [text]
    assert long.rejected_too_long == 0


def test_binary_noise_is_not_reported_as_too_long():
    rom = bytearray(0x1000)
    rom[0x1FF] = 0xFF
    rom[0x200] = 0x30  # unknown byte: real noise, not a truncated string
    _put_pointer(rom, 0x400, 0x200)

    result = extract.extract_rom(rom, max_bytes=64)
    assert result.rejected_invalid == 1
    assert result.rejected_too_long == 0


def _show(rom: bytearray, site: int, target: int) -> None:
    """loadpointer 0 <target>, callstd 2: the command pair behind a msgbox."""
    rom[site : site + 2] = b"\x0F\x00"
    _put_pointer(rom, site + 2, target)
    rom[site + 6 : site + 8] = b"\x09\x02"


def _sources(rom: bytearray) -> dict[str, str]:
    return {entry["id"]: entry["source"] for entry in extract.extract_rom(rom).catalog["entries"]}


def test_message_command_into_a_longer_string_is_its_own_entry():
    rom = bytearray(0x1000)
    rom[0x1FF] = 0xFF
    _put_string(rom, 0x200, "Look at that! It is over there.")
    second = 0x200 + len("Look at that! ")
    _show(rom, 0x400, 0x200)
    _show(rom, 0x420, second)
    _show(rom, 0x440, second + 1)  # stale pointer, cuts into the word
    assert _sources(rom) == {"str.200": "Look at that! It is over there.", f"str.{second:x}": "It is over there."}


def test_script_in_front_of_its_message_is_no_text():
    rom = bytearray(0x1000)
    rom[0x1FF] = 0xFF
    _show(rom, 0x200, 0x20A)
    rom[0x208:0x20A] = b"\x02\x02"
    _put_string(rom, 0x20A, "Something is on the television.")
    _put_pointer(rom, 0x400, 0x200)  # the map calls the script, not the text
    assert _sources(rom) == {"str.20a": "Something is on the television."}
