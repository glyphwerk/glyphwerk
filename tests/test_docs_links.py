"""Validate local Markdown link targets without network access."""
from __future__ import annotations

import re
from pathlib import Path
from urllib.parse import unquote, urlsplit

_LINK_RE = re.compile(r"!?\[[^\]]*\]\(\s*(?P<target><[^>]+>|[^\s)]+)")
_REFERENCE_RE = re.compile(r"^\s*\[[^\]]+\]:\s*(?P<target><[^>]+>|[^\s]+)")
_FENCE_RE = re.compile(r"^ {0,3}(?:`{3,}|~{3,})")
_EXCLUDED_DIRS = {
    ".git",
    ".pytest_cache",
    ".ruff_cache",
    ".venv",
    "build",
    "dist",
    "node_modules",
    "venv",
}


def _targets(line: str):
    for match in _LINK_RE.finditer(re.sub(r"`[^`]*`", "", line)):
        yield match.group("target")
    reference = _REFERENCE_RE.match(line)
    if reference:
        yield reference.group("target")


def _clean_target(target: str) -> str:
    target = target.strip()
    if target.startswith("<") and target.endswith(">"):
        target = target[1:-1]
    # Link titles are normally separated by whitespace, but this also handles
    # the optional title form accepted by the expression above.
    return target.strip("\"'")


def check_markdown_file(source: Path, root: Path) -> list[str]:
    """Return ``source:line`` diagnostics for missing non-external targets."""
    errors: list[str] = []
    in_fence = False
    lines = source.read_text(encoding="utf-8").splitlines()

    for line_number, line in enumerate(lines, start=1):
        if _FENCE_RE.match(line):
            in_fence = not in_fence
            continue
        if in_fence:
            continue

        for raw_target in _targets(line):
            target = _clean_target(raw_target)
            if not target or target.startswith("#"):
                continue

            parsed = urlsplit(target)
            if parsed.scheme or parsed.netloc or target.startswith("//"):
                continue

            path_part = unquote(parsed.path)
            if not path_part:
                # Query-only and fragment-only references point at this file.
                continue

            if path_part.startswith("/"):
                candidate = root / path_part.lstrip("/")
            else:
                candidate = source.parent / path_part

            if not candidate.exists():
                rel_source = source.relative_to(root).as_posix()
                errors.append(
                    f"{rel_source}:{line_number}: broken relative link {target!r}; "
                    f"target does not exist: {candidate}"
                )

    return errors


def markdown_files(root: Path):
    for source in sorted(root.rglob("*.md")):
        relative_parts = source.relative_to(root).parts
        if any(part in _EXCLUDED_DIRS for part in relative_parts):
            continue
        if source.is_file():
            yield source


def check_relative_links(root: Path) -> list[str]:
    errors: list[str] = []
    for source in markdown_files(root):
        errors.extend(check_markdown_file(source, root))
    return errors


def test_existing_targets_and_fragments_pass(tmp_path: Path):
    (tmp_path / "README.md").write_text("# Install\n", encoding="utf-8")
    docs = tmp_path / "docs"
    docs.mkdir()
    guide = docs / "guide.md"
    guide.write_text(
        "# Guide\n\n"
        "[Installation](../README.md#install) and [this section](#guide).\n"
        "A query is ignored too: [README](../README.md?raw=1).\n",
        encoding="utf-8",
    )

    assert check_relative_links(tmp_path) == []


def test_broken_target_reports_source_and_line(tmp_path: Path):
    docs = tmp_path / "docs"
    docs.mkdir()
    source = docs / "guide.md"
    source.write_text(
        "# Guide\n\nIntro.\n\n[Missing page](missing.md#section)\n",
        encoding="utf-8",
    )

    errors = check_relative_links(tmp_path)

    assert len(errors) == 1
    assert "docs/guide.md:5" in errors[0]
    assert "missing.md#section" in errors[0]
    assert "target does not exist" in errors[0]


def test_external_and_code_block_links_are_ignored(tmp_path: Path):
    source = tmp_path / "README.md"
    source.write_text(
        "[HTTPS](https://example.invalid/missing) "
        "[HTTP](http://example.invalid/missing) "
        "[mail](mailto:maintainer@example.invalid)\n\n"
        "```md\n[example](not-a-real-file.md)\n```\n\n"
        "`[inline code](also-not-a-real-file.md)`\n",
        encoding="utf-8",
    )

    assert check_relative_links(tmp_path) == []


def test_every_repository_markdown_target_resolves():
    root = Path(__file__).resolve().parents[1]

    assert check_relative_links(root) == []
