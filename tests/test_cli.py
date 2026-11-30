"""Smoke tests for the unified CLI entry point (issue #27)."""

import json

import pytest

from glyphwerk.cli import main


def test_encode_hallo_returns_zero_and_expected_json(capsys):
    rc = main(["encode", "Hallo"])
    data = json.loads(capsys.readouterr().out)
    assert rc == 0
    assert data["bytes"] == 5
    assert data["unencodable"] == []


def test_decode_encoded_hex_prints_source(capsys):
    main(["encode", "Hallo"])
    hexstr = json.loads(capsys.readouterr().out)["hex"]
    rc = main(["decode", hexstr])
    assert rc == 0
    assert capsys.readouterr().out.strip() == "Hallo"


def test_width_ok_within_budget(capsys):
    rc = main(["width", "Hallo", "--max-px", "208"])
    data = json.loads(capsys.readouterr().out)
    assert rc == 0
    assert data["ok"] is True


def test_width_overflow_exits_one(capsys):
    rc = main(["width", "W" * 40, "--max-px", "50"])
    data = json.loads(capsys.readouterr().out)
    assert rc == 1
    assert data["overflow_lines"]


def test_version_exits_zero():
    with pytest.raises(SystemExit) as exc:
        main(["--version"])
    assert exc.value.code == 0
