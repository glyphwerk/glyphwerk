"""Command-line behavior tests."""

from glyphwerk.cli import main


def test_decode_rejects_invalid_hex_without_traceback(capsys):
    assert main(["decode", "zz"]) == 2

    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == "error: not valid hex: zz\n"


def test_decode_keeps_valid_hex_behavior(capsys):
    assert main(["decode", "BB BC"]) == 0

    captured = capsys.readouterr()
    assert captured.out == "AB\n"
    assert captured.err == ""
