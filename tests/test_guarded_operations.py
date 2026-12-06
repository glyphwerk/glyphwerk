import json
import struct

import pytest

from glyphwerk.cli import main
from glyphwerk.rom.operations import apply_operations, interior_references, sha256


def operation_fixture(*, pointer=False):
    base = bytearray(0x400)
    if pointer:
        struct.pack_into("<I", base, 0x251, 0x08000301)
    base[0x300:0x303] = b"abc"
    expected = bytearray(base)
    expected[0x300:0x303] = b"def"
    spec = {"input_sha256": sha256(base), "output_sha256": sha256(expected),
            "ops": [{"offset": "0x300", "expected_hex": "61 62 63", "replace_hex": "64 65 66"}]}
    return bytes(base), bytes(expected), spec


def test_guard_pins_offsets_and_overlap():
    base, expected, spec = operation_fixture()
    patched, ops = apply_operations(base, spec)
    assert patched == expected and len(ops) == 1
    with pytest.raises(ValueError, match="input_sha256"):
        apply_operations(b"!" + base[1:], spec)
    with pytest.raises(ValueError, match="output_sha256"):
        apply_operations(base, {**spec, "output_sha256": "0" * 64})
    row, = spec["ops"]
    with pytest.raises(ValueError, match="writable range"):
        apply_operations(base, {**spec, "ops": [{**row, "offset": 0x80}]})
    with pytest.raises(ValueError, match="Old bytes"):
        apply_operations(base, {**spec, "ops": [{**row, "expected_hex": "11 22 33"}]})
    with pytest.raises(ValueError, match="Overlapping"):
        apply_operations(base, {**spec, "ops": [row, row]})


def test_interior_pointer_review_is_bound_to_source_and_target(tmp_path):
    base, expected, spec = operation_fixture(pointer=True)
    patched, ops = apply_operations(base, spec)
    hit, = interior_references(patched, ops, {})
    assert (hit.source, hit.target, hit.classification) == (0x251, 0x301, "unknown")
    with pytest.raises(ValueError, match="no longer matches"):
        interior_references(patched, ops, {(0x251, 0x302): "data"})

    base_file, spec_file, output_file = (tmp_path / name for name in ("base", "ops.json", "out"))
    base_file.write_bytes(base)
    spec_file.write_text(json.dumps({"lines": {"demo": spec}}))
    cmd = ["operations", "--base", str(base_file), "--operations", str(spec_file), "--out", str(output_file)]
    assert main(cmd) == 2
    cmd += ["--line", "demo"]
    assert main(cmd) == 1 and not output_file.exists()
    review = tmp_path / "review.json"
    cmd += ["--review", str(review)]
    for kind in ("table", "script", "literal"):
        review.write_text(json.dumps({"references": [{"source": "0x251", "target": "0x301", "classification": kind}]}))
        assert main(cmd) == 1 and not output_file.exists()
    review.write_text(json.dumps({"references": [{"source": "0x251", "target": "0x301", "classification": "data"}]}))
    assert main(cmd) == 0 and output_file.read_bytes() == expected
    assert main(cmd) == 2


def _second_step(rom):
    after = bytearray(rom)
    after[0x320:0x322] = b"xy"
    return bytes(after), {"input_sha256": sha256(rom), "output_sha256": sha256(after),
                          "ops": [{"offset": "0x320", "expected_hex": "00 00", "replace_hex": "78 79"}]}


def _write_chain(tmp_path, base, specs):
    base_file = tmp_path / "base"
    base_file.write_bytes(base)
    paths = []
    for number, spec in enumerate(specs, 1):
        path = tmp_path / f"step{number}.json"
        path.write_text(json.dumps(spec))
        paths.append(str(path))
    return str(base_file), paths


def test_operation_chain_applies_in_order_and_writes_only_at_the_end(tmp_path, capsys):
    base, first_out, first = operation_fixture()
    final, second = _second_step(first_out)
    base_file, paths = _write_chain(tmp_path, base, [first, second])
    out = tmp_path / "out"
    assert main(["operations", "--base", base_file, "--operations", *paths, "--out", str(out)]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["ok"] and report["steps_done"] == report["steps_total"] == 2
    assert [step["output_sha256"] for step in report["steps"]] == [sha256(first_out), sha256(final)]
    assert report["steps"][1]["input_sha256"] == report["steps"][0]["output_sha256"]
    assert report["steps"][0]["bytes_changed"] == 3 and report["steps"][1]["bytes_changed"] == 2
    assert out.read_bytes() == final


def test_operation_chain_rejects_wrong_order_and_names_the_step(tmp_path, capsys):
    base, first_out, first = operation_fixture()
    _, second = _second_step(first_out)
    base_file, paths = _write_chain(tmp_path, base, [second, first])
    out = tmp_path / "out"
    assert main(["operations", "--base", base_file, "--operations", *paths, "--out", str(out)]) == 2
    assert "step 1 (step1.json)" in capsys.readouterr().err and not out.exists()


def test_operation_chain_stops_at_an_unreviewed_step_and_writes_nothing(tmp_path, capsys):
    base, first_out, first = operation_fixture()
    with_pointer = bytearray(first_out)
    struct.pack_into("<I", with_pointer, 0x261, 0x08000321)
    # step 2 starts from a ROM that carries a pointer into its own operation
    first["output_sha256"] = sha256(with_pointer)
    first["ops"].append({"offset": "0x261", "expected_hex": "00 00 00 00", "replace_hex": "21 03 00 08"})
    final, second = _second_step(bytes(with_pointer))
    base_file, paths = _write_chain(tmp_path, base, [first, second])
    out = tmp_path / "out"
    cmd = ["operations", "--base", base_file, "--operations", *paths, "--out", str(out)]
    assert main(cmd) == 1 and not out.exists()
    report = json.loads(capsys.readouterr().out)
    assert report["steps_done"] == report["steps_total"] == 2 and report["output_sha256"] is None
    assert [step["ok"] for step in report["steps"]] == [True, False]
    empty, review = tmp_path / "empty.json", tmp_path / "review.json"
    empty.write_text(json.dumps({"references": []}))
    review.write_text(json.dumps({"references": [{"source": "0x261", "target": "0x321", "classification": "data"}]}))
    assert main(cmd + ["--review", str(review)]) == 2  # one review for two steps is ambiguous
    capsys.readouterr()
    assert main(cmd + ["--review", str(empty), str(review)]) == 0 and out.read_bytes() == final


def test_operation_start_requires_explicit_entry_review():
    base, _, spec = operation_fixture(pointer=True)
    patched, operations = apply_operations(base, spec)
    candidate = bytearray(patched)
    struct.pack_into("<I", candidate, 0x251, 0x08000300)
    hit, = interior_references(bytes(candidate), operations, {})
    assert (hit.target, hit.classification) == (0x300, "unknown")
    hit, = interior_references(bytes(candidate), operations, {(0x251, 0x300): "entry"})
    assert hit.classification == "entry"
    with pytest.raises(ValueError, match="not at the start"):
        interior_references(patched, operations, {(0x251, 0x301): "entry"})
