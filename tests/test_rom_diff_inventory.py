"""Tests for ``glyphwerk rom diff-inventory`` on synthetic ROM pairs (issue #233)."""
import json

import pytest

from glyphwerk.cli import main
from glyphwerk.codec.pcs import encode
from glyphwerk.rom.diff_inventory import diff_inventory, render_markdown
from glyphwerk.rom.operations import operations_from_diff

TEXT_AT = 0x100
DATA_AT = 0x300


def text_bytes(text: str) -> bytes:
    return encode(text, terminate=True)[0]


def make_rom(text: str = "HELLO WORLD, TRAINER") -> bytearray:
    rom = bytearray(0x400)
    rom[TEXT_AT - 1] = 0xFF
    rom[TEXT_AT:TEXT_AT + len(text_bytes(text))] = text_bytes(text)
    return rom


def with_text(rom: bytearray, text: str) -> bytearray:
    out = bytearray(rom)
    raw = text_bytes(text)
    out[TEXT_AT:TEXT_AT + len(raw)] = raw
    return out


def test_text_change_shows_old_and_new_string():
    old = make_rom()
    new = with_text(old, "HELLO WORLD, TEACHER")
    inventory = diff_inventory(bytes(old), bytes(new))
    assert inventory["summary"] == {"regions": 1, "text": 1, "data": 0, "changed_bytes": 3}
    row = inventory["regions"][0]
    assert row["kind"] == "TEXT"
    assert row["offset"] == f"0x{TEXT_AT:X}"
    assert row["old_text"] == "HELLO WORLD, TRAINER"
    assert row["new_text"] == "HELLO WORLD, TEACHER"


def test_data_change_shows_offset_length_and_hex():
    old = make_rom()
    new = bytearray(old)
    new[DATA_AT:DATA_AT + 3] = b"\x12\x34\x56"
    row = diff_inventory(bytes(old), bytes(new))["regions"][0]
    assert row["kind"] == "DATA"
    assert row["offset"] == f"0x{DATA_AT:X}"
    assert row["length"] == 3
    assert row["old_hex"] == "00 00 00"
    assert row["new_hex"] == "12 34 56"


def test_hex_preview_is_shortened_for_long_regions():
    old = make_rom()
    new = bytearray(old)
    new[DATA_AT:DATA_AT + 30] = b"\x01" * 30
    row = diff_inventory(bytes(old), bytes(new))["regions"][0]
    assert row["length"] == 30
    assert row["new_hex"].endswith(" ...")


def test_two_nearby_changes_merge_into_one_region():
    old = make_rom()
    new = bytearray(old)
    new[DATA_AT] = 0x11
    new[DATA_AT + 20] = 0x22
    merged = diff_inventory(bytes(old), bytes(new))
    assert merged["summary"]["regions"] == 1
    assert merged["regions"][0]["length"] == 21
    assert merged["regions"][0]["changed_bytes"] == 2
    split = diff_inventory(bytes(old), bytes(new), merge_distance=5)
    assert [row["offset"] for row in split["regions"]] == [f"0x{DATA_AT:X}", f"0x{DATA_AT + 20:X}"]


def test_two_changes_in_one_string_stay_one_text_region():
    old = make_rom("ABCDEFGHIJKLMNOPQRSTUVWXYZ")
    new = with_text(old, "xBCDEFGHIJKLMNOPQRSTUVWXYz")
    inventory = diff_inventory(bytes(old), bytes(new), merge_distance=2)
    assert inventory["summary"]["regions"] == 1
    assert inventory["regions"][0]["kind"] == "TEXT"
    assert inventory["regions"][0]["changed_bytes"] == 2


def test_operations_file_marks_coverage():
    old = bytes(make_rom())
    text_new = bytes(with_text(bytearray(old), "HELLO WORLD, TEACHER"))
    full = bytearray(text_new)
    full[DATA_AT] = 0x77
    ops = operations_from_diff(old, text_new)
    inventory = diff_inventory(old, bytes(full), operations=ops)
    by_kind = {row["kind"]: row["coverage"] for row in inventory["regions"]}
    assert by_kind == {"TEXT": "covered", "DATA": "uncovered"}
    assert inventory["summary"]["uncovered"] == 1
    assert inventory["summary"]["operations_without_change"] == 0
    assert "| Operations |" in render_markdown(inventory)


def test_operation_that_changes_nothing_is_counted():
    old = bytes(make_rom())
    new = bytearray(old)
    new[DATA_AT] = 0x77
    ops = operations_from_diff(old, bytes(new))
    ops["ops"].append({"offset": "0x380", "expected_hex": "00", "replace_hex": "01"})
    assert diff_inventory(old, bytes(new), operations=ops)["summary"]["operations_without_change"] == 1


def test_different_rom_lengths_report_the_tail():
    old = bytes(make_rom())
    grown = old + b"\x01" * 8
    added = diff_inventory(old, grown)
    assert added["old_size"] == len(old) and added["new_size"] == len(old) + 8
    row = added["regions"][-1]
    assert (row["tail"], row["length"], row["offset"]) == ("added", 8, f"0x{len(old):X}")
    removed = diff_inventory(grown, old)["regions"][-1]
    assert removed["tail"] == "removed"
    assert removed["old_hex"] == "01 " * 7 + "01"


def test_identical_roms_have_no_regions():
    rom = bytes(make_rom())
    assert diff_inventory(rom, rom)["summary"]["regions"] == 0


def test_negative_merge_distance_is_refused():
    with pytest.raises(ValueError):
        diff_inventory(b"\x00", b"\x01", merge_distance=-1)


def test_adjacent_string_changes_split_at_terminator():
    first_old = text_bytes("HELLO ONE")
    second_old = text_bytes("WORLD TWO")
    first_new = text_bytes("HELLO SIX")
    second_new = text_bytes("WORLD TEN")
    assert len(first_old) == len(first_new) and len(second_old) == len(second_new)

    old = bytearray(0x400)
    old[TEXT_AT - 1] = 0xFF
    old[TEXT_AT:TEXT_AT + len(first_old)] = first_old
    second_at = TEXT_AT + len(first_old)
    old[second_at:second_at + len(second_old)] = second_old

    new = bytearray(old)
    new[TEXT_AT:TEXT_AT + len(first_new)] = first_new
    new[second_at:second_at + len(second_new)] = second_new

    inventory = diff_inventory(bytes(old), bytes(new))
    assert inventory["summary"]["regions"] == 2
    assert inventory["summary"]["text"] == 2
    assert inventory["summary"]["data"] == 0
    row1, row2 = inventory["regions"]
    assert (row1["kind"], row1["offset"], row1["old_text"], row1["new_text"]) == (
        "TEXT", f"0x{TEXT_AT:X}", "HELLO ONE", "HELLO SIX"
    )
    assert (row2["kind"], row2["offset"], row2["old_text"], row2["new_text"]) == (
        "TEXT", f"0x{second_at:X}", "WORLD TWO", "WORLD TEN"
    )


def test_merged_text_and_data_separated_by_terminator():
    old = bytearray(0x400)
    old[TEXT_AT - 1] = 0xFF
    raw_old = text_bytes("ALPHA ONE")
    raw_new = text_bytes("ALPHA TWO")
    old[TEXT_AT:TEXT_AT + len(raw_old)] = raw_old
    data_pos = TEXT_AT + len(raw_old) + 4
    old[data_pos:data_pos + 2] = b"\x00\x00"
    old[data_pos - 1] = 0xFF

    new = bytearray(old)
    new[TEXT_AT:TEXT_AT + len(raw_new)] = raw_new
    new[data_pos:data_pos + 2] = b"\x12\x34"

    inventory = diff_inventory(bytes(old), bytes(new))
    assert [row["kind"] for row in inventory["regions"]] == ["TEXT", "DATA"]
    assert inventory["regions"][0]["old_text"] == "ALPHA ONE"
    assert inventory["regions"][0]["new_text"] == "ALPHA TWO"
    assert inventory["regions"][1]["offset"] == f"0x{data_pos:X}"


def test_binary_data_with_internal_terminator_stays_one_region():
    old = make_rom()
    old[DATA_AT + 10] = 0xFF
    new = bytearray(old)
    new[DATA_AT] = 0x11
    new[DATA_AT + 20] = 0x22
    inventory = diff_inventory(bytes(old), bytes(new))
    assert inventory["summary"] == {"regions": 1, "text": 0, "data": 1, "changed_bytes": 2}
    assert inventory["regions"][0]["length"] == 21


def test_cli_writes_json_and_markdown(tmp_path, capsys):
    old = make_rom()
    new = with_text(old, "HELLO WORLD, TEACHER")
    new[DATA_AT] = 0x42
    (tmp_path / "old.gba").write_bytes(bytes(old))
    (tmp_path / "new.gba").write_bytes(bytes(new))
    rc = main(["rom", "diff-inventory", str(tmp_path / "old.gba"), str(tmp_path / "new.gba"),
               "--json", str(tmp_path / "out" / "inv.json"), "--md", str(tmp_path / "out" / "inv.md")])
    assert rc == 0
    assert json.loads(capsys.readouterr().out)["regions"] == 2
    data = json.loads((tmp_path / "out" / "inv.json").read_text(encoding="utf-8"))
    assert [row["kind"] for row in data["regions"]] == ["TEXT", "DATA"]
    markdown = (tmp_path / "out" / "inv.md").read_text(encoding="utf-8")
    assert "| 0x100 |" in markdown and "TRAINER" in markdown


def test_cli_prints_markdown_without_outputs_and_rejects_bad_ops(tmp_path, capsys):
    old = make_rom()
    (tmp_path / "old.gba").write_bytes(bytes(old))
    (tmp_path / "new.gba").write_bytes(bytes(with_text(old, "HELLO WORLD, TEACHER")))
    paths = [str(tmp_path / "old.gba"), str(tmp_path / "new.gba")]
    assert main(["rom", "diff-inventory", *paths]) == 0
    assert capsys.readouterr().out.startswith("# ROM diff inventory")
    (tmp_path / "ops.json").write_text("{}", encoding="utf-8")
    assert main(["rom", "diff-inventory", *paths, "--ops", str(tmp_path / "ops.json")]) == 2
