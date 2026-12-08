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


def _script_and_data_fixture(*, with_script):
    """A string at 0x300, a data word and (optionally) a script operand that both point at 0x302."""
    base = bytearray(0x400)
    base[0x300:0x306] = b"abcdef"
    struct.pack_into("<I", base, 0x281, 0x08000302)  # incidental bytes inside a data table
    if with_script:
        base[0x23F:0x241] = b"\x0f\x00"  # script command with a 4-byte text operand
        struct.pack_into("<I", base, 0x241, 0x08000302)
    expected = bytearray(base)
    expected[0x300:0x306] = b"uvwxyz"
    spec = {"input_sha256": sha256(base), "output_sha256": sha256(expected),
            "ops": [{"offset": "0x300", "expected_hex": "61 62 63 64 65 66", "replace_hex": "75 76 77 78 79 7a"}]}
    return bytes(base), bytes(expected), spec


def test_only_the_reviewed_data_pattern_lets_the_release_step_pass(tmp_path):
    review = tmp_path / "review.json"
    review.write_text(json.dumps({"references": [
        {"source": "0x281", "target": "0x302", "classification": "data"}]}))

    base, _, spec = _script_and_data_fixture(with_script=True)
    patched, ops = apply_operations(base, spec)
    hits = {(hit.source, hit.classification) for hit in interior_references(patched, ops, {(0x281, 0x302): "data"})}
    assert hits == {(0x241, "unknown"), (0x281, "data")}
    base_file, spec_file, out = tmp_path / "with_script.gba", tmp_path / "ops.json", tmp_path / "out.gba"
    base_file.write_bytes(base)
    spec_file.write_text(json.dumps(spec))
    cmd = ["operations", "--base", str(base_file), "--operations", str(spec_file), "--review", str(review)]
    assert main(cmd + ["--out", str(out)]) == 1 and not out.exists()

    base, expected, spec = _script_and_data_fixture(with_script=False)
    base_file.write_bytes(base)
    spec_file.write_text(json.dumps(spec))
    assert main(cmd + ["--out", str(out)]) == 0 and out.read_bytes() == expected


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
