"""Synthetic cases for the repository hygiene and secret scanner (issue #13)."""
import pytest

from glyphwerk.gates.secret_scan import scan_directory


def test_banned_binary_extensions_are_reported(tmp_path):
    for name in ("game.gba", "save.sav", "patch.bps"):
        (tmp_path / name).write_bytes(b"not a real artifact")
    rules = [finding.rule for finding in scan_directory(tmp_path)]
    assert rules == ["BANNED_EXTENSION"] * 3


def test_harmless_documentation_is_clean(tmp_path):
    (tmp_path / "README.md").write_text("All synthetic fixtures, no game data.\n", encoding="utf-8")
    assert scan_directory(tmp_path) == []


def test_fake_github_token_is_reported(tmp_path):
    # Build the token-shaped value at runtime so this file stays clean for our own scan.
    token = "gh" + "p_" + "A" * 30
    (tmp_path / "settings.py").write_text(f'TOKEN = "{token}"\n', encoding="utf-8")
    findings = scan_directory(tmp_path)
    assert [finding.rule for finding in findings] == ["GITHUB_TOKEN"]


def test_windows_user_path_is_reported(tmp_path):
    private_path = "C:" + "\\" + "Users" + "\\" + "someone" + "\\" + "x"
    (tmp_path / "notes.md").write_text(f"Built at {private_path}\n", encoding="utf-8")
    findings = scan_directory(tmp_path)
    assert [finding.rule for finding in findings] == ["WINDOWS_USER_PATH"]


@pytest.mark.parametrize("ignored", [".git", "__pycache__", ".venv"])
def test_ignored_directories_are_skipped(tmp_path, ignored):
    nested = tmp_path / ignored
    nested.mkdir()
    token = "gh" + "p_" + "B" * 30
    (nested / "leak.py").write_text(f'TOKEN = "{token}"\n', encoding="utf-8")
    assert scan_directory(tmp_path) == []


def test_extra_banned_substring_is_case_insensitive(tmp_path):
    (tmp_path / "notes.md").write_text("Please keep SecretWord out.\n", encoding="utf-8")
    findings = scan_directory(tmp_path, extra_banned_substrings=["secretword"])
    assert [finding.rule for finding in findings] == ["BANNED_SUBSTRING"]


def test_clean_tree_returns_no_findings(tmp_path):
    (tmp_path / "package.py").write_text("VALUE = 42\n", encoding="utf-8")
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "guide.md").write_text("Nothing private here.\n", encoding="utf-8")
    assert scan_directory(tmp_path) == []
