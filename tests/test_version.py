import re
import tomllib
from pathlib import Path

import glyphwerk

ROOT = Path(__file__).resolve().parents[1]


def test_package_version_matches_pyproject():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    assert project["version"] == glyphwerk.__version__


def test_changelog_has_a_section_for_the_current_version():
    changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    assert re.search(rf"^## {re.escape(glyphwerk.__version__)}\b", changelog, re.MULTILINE)
