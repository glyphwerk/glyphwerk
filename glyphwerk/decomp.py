"""Decomp projects: extract text from a pokeemerald/pokefirered-style source tree and write translations back.

Binary hacks keep their text in the ROM; decomp hacks keep it in source files and the project's own ``make``
builds the ROM. This module turns that source text into a normal Glyphwerk catalog, so ``l10n check``,
``ai suggest``, PO/XLIFF exchange and the review workshop work unchanged, and writes approved targets back.

Two source forms are read:

- assembler text in ``*.inc`` / ``*.s``: a label line (``Text_Hello::``) followed by one or more
  ``.string "..."`` lines; the lines are joined, a trailing ``$`` (end of string) is kept as terminator;
- C text: ``_("...")`` and ``COMPOUND_STRING("...")``, including adjacent literals ``_("a" "b")``.

Text stays in the decomp notation (``\\n``, ``\\l``, ``\\p``, ``{PLAYER}``), which is also Glyphwerk's codec notation.
Each entry carries ``origin`` (file, line, kind) so ``apply`` can find it again. ``apply`` is fail-closed: if the
text at that place no longer equals the catalog's ``source``, the entry is skipped and reported, never guessed.
AI drafts (``"review": "ai"``) are only written with ``include_ai=True``.

No game text ships with Glyphwerk; this works on the user's own checkout.
"""
from __future__ import annotations

import re
from pathlib import Path

ASM_SUFFIXES = (".inc", ".s")
C_SUFFIXES = (".c", ".h")
SKIP_DIRS = {".git", "build", "tools", "node_modules"}

_LABEL = re.compile(r"^([A-Za-z_]\w*)::?\s*(?:@.*)?$")
_STRING_LINE = re.compile(r'^(\s*)\.string\s+"((?:[^"\\]|\\.)*)"\s*(?:@.*)?$')
_C_TEXT = re.compile(r'\b(_|COMPOUND_STRING)\(\s*((?:"(?:[^"\\\n]|\\.)*"\s*)+)\)')
_C_LITERAL = re.compile(r'"((?:[^"\\\n]|\\.)*)"')
_C_NAME = re.compile(r"(\w+)\s*\[\s*\w*\s*\]\s*=\s*$")
_BREAK = re.compile(r"(\\[nlp])")
_ID_SAFE = re.compile(r"[^A-Za-z0-9_.:/-]")


def _rel(path: Path, root: Path) -> str:
    return path.relative_to(root).as_posix()


def _source_files(root: Path):
    for path in sorted(root.rglob("*")):
        if not path.is_file() or any(part in SKIP_DIRS for part in path.relative_to(root).parts[:-1]):
            continue
        if path.suffix in ASM_SUFFIXES or path.suffix in C_SUFFIXES:
            yield path


def _unique(key: str, seen: set[str]) -> str:
    key = _ID_SAFE.sub("_", key)[:200]
    if key not in seen:
        seen.add(key)
        return key
    n = 2
    while f"{key[:195]}.{n}" in seen:
        n += 1
    key = f"{key[:195]}.{n}"
    seen.add(key)
    return key


def _asm_entries(path: Path, rel: str, seen: set[str]) -> list[dict]:
    entries, label, block, start = [], None, [], 0
    lines = path.read_text(encoding="utf-8", errors="strict").splitlines()

    def flush():
        nonlocal block, label
        if block:
            label_used = label
            label = None  # one label names one block; a later unlabeled block gets its line number
            text = "".join(block)
            origin = {"file": rel, "line": start, "kind": "asm"}
            if text.endswith("$"):
                text, origin["terminator"] = text[:-1], "$"
            key = _unique(f"{rel}:{label_used}" if label_used else f"{rel}:L{start}", seen)
            entries.append({"id": key, "source": text, "target": "", "placement": "relocate", "origin": origin})
        block = []

    for number, line in enumerate(lines, 1):
        found = _STRING_LINE.match(line)
        if found:
            if not block:
                start = number
            block.append(found.group(2))
            continue
        flush()
        named = _LABEL.match(line.strip())
        label = named.group(1) if named else (label if not line.strip() else None)
    flush()
    return entries


def _line_of(text: str, offset: int) -> int:
    return text.count("\n", 0, offset) + 1


def _c_entries(path: Path, rel: str, seen: set[str]) -> list[dict]:
    content = path.read_text(encoding="utf-8", errors="strict")
    entries = []
    for found in _C_TEXT.finditer(content):
        text = "".join(_C_LITERAL.findall(found.group(2)))
        line = _line_of(content, found.start())
        before = content[content.rfind("\n", 0, found.start()) + 1:found.start()]
        named = _C_NAME.search(before)
        key = _unique(f"{rel}:{named.group(1)}" if named else f"{rel}:L{line}", seen)
        entries.append({"id": key, "source": text, "target": "", "placement": "relocate",
                        "origin": {"file": rel, "line": line, "kind": "c", "macro": found.group(1)}})
    return entries


def extract(root: str | Path, *, language: str = "de", source_language: str = "en",
            window: str | None = None) -> dict:
    """Read every text of a decomp tree into a catalog (``schema_version`` 1)."""
    root = Path(root)
    if not root.is_dir():
        raise ValueError(f"Not a directory: {root}")
    seen: set[str] = set()
    entries: list[dict] = []
    for path in _source_files(root):
        rel = _rel(path, root)
        found = _asm_entries(path, rel, seen) if path.suffix in ASM_SUFFIXES else _c_entries(path, rel, seen)
        for entry in found:
            if not entry["source"]:
                continue
            if window and entry["origin"]["kind"] == "asm":
                entry["window"] = window
            entries.append(entry)
    if not entries:
        raise ValueError(f"No .string or _(\"...\") text found under {root}")
    return {"schema_version": 1, "source_language": source_language, "language": language,
            "decomp_root": root.name, "entries": entries}


def _escape(text: str) -> str:
    if "\n" in text or "\r" in text:
        raise ValueError("target contains a real line break; use \\n, \\l or \\p")
    return re.sub(r'(?<!\\)"', r'\\"', text)


def _chunks(text: str) -> list[str]:
    """Split after each \\n, \\l, \\p so the written .string lines read like the original."""
    parts, out = _BREAK.split(text), []
    for i in range(0, len(parts), 2):
        piece = parts[i] + (parts[i + 1] if i + 1 < len(parts) else "")
        if piece:
            out.append(piece)
    return out or [""]


def _apply_asm(lines: list[str], entry: dict, target: str) -> bool:
    origin = entry["origin"]
    first = origin["line"] - 1
    end = first
    while end < len(lines) and _STRING_LINE.match(lines[end]):
        end += 1
    if end == first:
        return False
    current = "".join(_STRING_LINE.match(lines[k]).group(2) for k in range(first, end))
    terminator = origin.get("terminator", "")
    if current != entry["source"] + terminator:
        return False
    indent = _STRING_LINE.match(lines[first]).group(1)
    chunks = _chunks(_escape(target))
    chunks[-1] += terminator
    lines[first:end] = [f'{indent}.string "{chunk}"' for chunk in chunks]
    return True


def _apply_c(content: str, entry: dict, target: str) -> str | None:
    want = entry["origin"]["line"]
    for found in _C_TEXT.finditer(content):
        line = _line_of(content, found.start())
        if line < want:
            continue
        if line > want:
            return None
        if "".join(_C_LITERAL.findall(found.group(2))) != entry["source"]:
            continue
        macro = entry["origin"].get("macro", found.group(1))
        return content[:found.start()] + f'{macro}("{_escape(target)}")' + content[found.end():]
    return None


def apply(root: str | Path, catalog: dict, *, include_ai: bool = False, dry_run: bool = False) -> dict:
    """Write targets back into the tree. Returns counts and the ids that were skipped and why."""
    root = Path(root)
    report = {"written": [], "unchanged": 0, "untranslated": 0, "ai_skipped": [], "drift": [], "no_origin": []}
    by_file: dict[str, list[dict]] = {}
    for entry in catalog["entries"]:
        target, origin = entry.get("target", ""), entry.get("origin")
        if not origin or origin.get("kind") not in ("asm", "c"):
            report["no_origin"].append(entry["id"])
        elif not target:
            report["untranslated"] += 1
        elif target == entry["source"]:
            report["unchanged"] += 1
        elif entry.get("review") == "ai" and not include_ai:
            report["ai_skipped"].append(entry["id"])
        else:
            by_file.setdefault(origin["file"], []).append(entry)
    for rel, entries in sorted(by_file.items()):
        path = (root / rel).resolve()
        if root.resolve() not in path.parents or not path.is_file():
            report["drift"].extend(e["id"] for e in entries)
            continue
        raw = path.read_bytes()
        newline = "\r\n" if b"\r\n" in raw else "\n"
        content = raw.decode("utf-8")
        changed = False
        # bottom-up, so earlier line numbers stay valid while later blocks change length
        for entry in sorted(entries, key=lambda e: e["origin"]["line"], reverse=True):
            if entry["origin"]["kind"] == "asm":
                lines = content.splitlines()
                ok = _apply_asm(lines, entry, entry["target"])
                if ok:
                    content = newline.join(lines) + (newline if content.endswith(("\n", "\r\n")) else "")
            else:
                new = _apply_c(content, entry, entry["target"])
                ok = new is not None
                if ok:
                    content = new
            (report["written"] if ok else report["drift"]).append(entry["id"])
            changed = changed or ok
        if changed and not dry_run:
            path.write_bytes(content.encode("utf-8"))
    report["ok"] = not report["drift"]
    return report
