"""Decomp projects: extract text from a pokeemerald/pokefirered-style source tree and write translations back.

Binary hacks keep their text in the ROM; decomp hacks keep it in source files and the project's own ``make``
builds the ROM. This module turns that source text into a normal Glyphwerk catalog, so ``l10n check``,
``ai suggest``, PO/XLIFF exchange and the review workshop work unchanged, and writes approved targets back.

Three source forms are read:

- assembler text in ``*.inc`` / ``*.s``: a label line (``Text_Hello::``) followed by one or more
  ``.string "..."`` lines; the lines are joined, a trailing ``$`` (end of string) is kept as terminator;
- C text: ``_("...")`` and ``COMPOUND_STRING("...")``, including adjacent literals ``_("a" "b")``. Comments between
  the literals are allowed. Text split by ``#if``/``#else``/``#endif`` becomes one entry per piece. A call that mixes
  literals with another macro is not read; ``extract`` lists it under ``skipped`` so nobody misses it;
- Poryscript (``*.pory``): ``.string`` lines inside ``raw`` blocks and ``format("...")``. The ``.inc`` that
  Poryscript generates next to a ``.pory`` is left out, because the next build overwrites it. Any other quoted
  text in a ``.pory`` is listed under ``skipped``.

Text stays in the decomp notation (``\\n``, ``\\l``, ``\\p``, ``{PLAYER}``), which is also Glyphwerk's codec notation.
Each entry carries ``origin`` (file, line, kind) so ``apply`` can find it again. ``apply`` is fail-closed: if the
text at that place no longer equals the catalog's ``source``, the entry is skipped and reported, never guessed.
AI drafts (``"review": "ai"``) are only written with ``include_ai=True``.

No game text ships with Glyphwerk; this works on the user's own checkout.
"""
from __future__ import annotations

import re
from bisect import bisect_right
from collections.abc import Iterable, Iterator
from pathlib import Path, PurePosixPath
from typing import NamedTuple

ASM_SUFFIXES = (".inc", ".s")
C_SUFFIXES = (".c", ".h")
PORY_SUFFIX = ".pory"
SKIP_DIRS = {".git", "build", "tools", "node_modules"}
TEST_DIR = "test"  # unit-test fixtures at the top of pokeemerald-expansion, not game text

_LABEL = re.compile(r"^([A-Za-z_]\w*)::?\s*(?:@.*)?$")
_STRING_LINE = re.compile(r'^(\s*)\.string\s+"((?:[^"\\]|\\.)*)"\s*(?:@.*)?$')
_C_CALL = re.compile(r"\b(_|COMPOUND_STRING)\(")
_PORY_CALL = re.compile(r"\b(format)\(")
_PORY_TEXT = re.compile(r'"(?:[^"\\\n]|\\.)*[A-Za-z](?:[^"\\\n]|\\.)*"')
_C_TOKEN = re.compile(r"""
    (?P<space>\s+)
  | "(?P<text>(?:[^"\\\n]|\\.)*)"
  | (?P<comment>//[^\n]*|/\*.*?\*/)
  | (?P<directive>\#(?:\\\r?\n|[^\n])*)
  | (?P<open>\()
  | (?P<close>\))
  | (?P<other>[A-Za-z_]\w*|.)
""", re.S | re.X)
_C_NAME = re.compile(r"(\w+)\s*\[\s*\w*\s*\]\s*=\s*$")
_BREAK = re.compile(r"(\\p(?!k\\mn)|\\[nl])")  # ``\\pk\\mn`` is the PKMN ligature, not a page
_C_QUIET = re.compile(r"""'(?:[^'\\\n]|\\.)'|"(?:[^"\\\n]|\\.)*"|//[^\n]*|/\*.*?\*/""", re.S)
_ID_SAFE = re.compile(r"[^A-Za-z0-9_.:/-]")


def _rel(path: Path, root: Path) -> str:
    return path.relative_to(root).as_posix()


def _source_files(root: Path, exclude: Iterable[str] = ()):
    excluded = [tuple(PurePosixPath(item.replace("\\", "/")).parts) for item in exclude]
    if any(not item or ".." in item or item[0].endswith((":", "/")) for item in excluded):
        raise ValueError("exclude takes folders or files relative to the source tree")
    for path in sorted(root.rglob("*")):
        parts = path.relative_to(root).parts
        if not path.is_file() or any(part in SKIP_DIRS for part in parts[:-1]):
            continue
        if any(parts[:len(item)] == item for item in excluded):
            continue
        if path.suffix == ".inc" and path.with_suffix(PORY_SUFFIX).is_file():
            continue
        if path.suffix in ASM_SUFFIXES or path.suffix in C_SUFFIXES or path.suffix == PORY_SUFFIX:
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


def _terminated(text: str) -> bool:
    """True when the text ends with ``$`` as end-of-string mark, not with an escaped ``\\$``."""
    body = text[:-1]
    return text.endswith("$") and (len(body) - len(body.rstrip("\\"))) % 2 == 0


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
            if _terminated(text):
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
            if _terminated(found.group(2)):
                flush()  # the next .string starts a new text, even without a blank line
            continue
        flush()
        named = _LABEL.match(line.strip())
        label = named.group(1) if named else (label if not line.strip() else None)
    flush()
    return entries


def _line_of(text: str, offset: int) -> int:
    return text.count("\n", 0, offset) + 1


class _Piece(NamedTuple):
    """Neighbouring string literals of one call: their joined text and where they stand in the file."""

    text: str
    start: int
    end: int


class _Call(NamedTuple):
    macro: str
    start: int
    pieces: list[_Piece]
    split: bool  # preprocessor lines between the pieces
    readable: bool  # False: literals are mixed with something else, for example another macro


def _c_calls(content: str, macros: re.Pattern[str] = _C_CALL) -> Iterator[_Call]:
    """Every ``_( )`` / ``COMPOUND_STRING( )`` call that contains at least one string literal."""
    position = 0
    quiet = [match.span() for match in _C_QUIET.finditer(content)]  # comments and literals hold no calls
    begins = [begin for begin, _ in quiet]
    while found := macros.search(content, position):
        inside = bisect_right(begins, found.start()) - 1
        if inside >= 0 and found.start() < quiet[inside][1]:
            position = quiet[inside][1]
            continue
        pieces: list[_Piece] = []
        depth, at, split, readable, joined = 1, found.end(), False, True, False
        branches: list[int] = []  # depth at each open #if; every branch may close the call itself
        while (depth or branches) and (token := _C_TOKEN.match(content, at)):
            at = token.end()
            kind = token.lastgroup
            if kind == "directive":
                split, joined = True, False
                word = token.group()[1:].split()[:1]
                if word and word[0].startswith("if"):
                    branches.append(depth)
                elif word and word[0].startswith("el") and branches:
                    depth = branches[-1]
                elif word == ["endif"] and branches:
                    branches.pop()
            elif not depth:  # the rest of a branch after its closing parenthesis
                if kind == "text" or token.group() in ("_", "COMPOUND_STRING"):
                    readable = False
            elif kind == "text":
                if joined:
                    last = pieces[-1]
                    pieces[-1] = _Piece(last.text + token.group("text"), last.start, at)
                else:
                    pieces.append(_Piece(token.group("text"), token.start(), at))
                joined = True
            elif kind == "close":
                depth -= 1
            elif kind == "open":
                depth, readable = depth + 1, False
            elif kind == "other":
                readable = False
                if token.group() in ";{}":
                    break  # not a call after all; never run on through the file
        position = max(found.end(), at) if readable and not depth else found.end()
        if pieces and not depth:
            yield _Call(found.group(1), found.start(), pieces, split, readable)


def _c_entries(path: Path, rel: str, seen: set[str], skipped: list[dict]) -> list[dict]:
    content = path.read_text(encoding="utf-8", errors="strict")
    entries = []
    for call in _c_calls(content):
        line = _line_of(content, call.start)
        if not call.readable:
            skipped.append({"file": rel, "line": line, "reason": "text is mixed with another macro"})
            continue
        before = content[content.rfind("\n", 0, call.start) + 1:call.start]
        named = _C_NAME.search(before)
        name = f"{rel}:{named.group(1)}" if named else f"{rel}:L{line}"
        for number, piece in enumerate(call.pieces, 1):
            origin = {"file": rel, "line": line, "kind": "c", "macro": call.macro}
            if call.split:
                origin.update(line=_line_of(content, piece.start), piece=number)
            key = _unique(f"{name}:piece{number}" if call.split else name, seen)
            entries.append({"id": key, "source": piece.text, "target": "", "placement": "relocate",
                            "origin": origin})
    return entries


def extract(root: str | Path, *, language: str = "de", source_language: str = "en",
            window: str | None = None, exclude: Iterable[str] = (), include_tests: bool = False) -> dict:
    """Read every text of a decomp tree into a catalog (``schema_version`` 1).

    ``exclude`` names folders or files relative to ``root``. The top-level ``test`` folder is left out unless
    ``include_tests`` is set. Calls that cannot be read are listed under ``skipped`` in the catalog.
    """
    root = Path(root)
    if not root.is_dir():
        raise ValueError(f"Not a directory: {root}")
    seen: set[str] = set()
    entries: list[dict] = []
    skipped: list[dict] = []
    for path in _source_files(root, [*exclude, *([] if include_tests else [TEST_DIR])]):
        rel = _rel(path, root)
        found = (_asm_entries(path, rel, seen) if path.suffix in ASM_SUFFIXES
                 else _pory_entries(path, rel, seen, skipped) if path.suffix == PORY_SUFFIX
                 else _c_entries(path, rel, seen, skipped))
        for entry in found:
            if not entry["source"]:
                continue
            if window and entry["origin"]["kind"] == "asm":
                entry["window"] = window
            entries.append(entry)
    if not entries:
        raise ValueError(f"No .string or _(\"...\") text found under {root}")
    return {"schema_version": 1, "source_language": source_language, "language": language,
            "decomp_root": root.name, "skipped": skipped, "entries": entries}


def _escape(text: str) -> str:
    if "\n" in text or "\r" in text:
        raise ValueError("target contains a real line break; use \\n, \\l or \\p")
    if (len(text) - len(text.rstrip("\\"))) % 2:
        raise ValueError("target ends with a single backslash, which would swallow the closing quote")
    return re.sub(r'(\\*)"', lambda m: m.group(0) if len(m.group(1)) % 2 else m.group(1) + '\\"', text)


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
    while end < len(lines) and (found := _STRING_LINE.match(lines[end])):
        end += 1
        if _terminated(found.group(2)):
            break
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


def _pory_entries(path: Path, rel: str, seen: set[str], skipped: list[dict]) -> list[dict]:
    entries = _asm_entries(path, rel, seen)
    content = path.read_text(encoding="utf-8", errors="strict")
    covered: list[tuple[int, int]] = []
    for call in _c_calls(content, _PORY_CALL):
        if not call.readable or call.split:
            continue
        piece, line = call.pieces[0], _line_of(content, call.start)
        covered.append((piece.start, piece.end))
        entries.append({"id": _unique(f"{rel}:L{line}", seen), "source": piece.text, "target": "",
                        "placement": "relocate", "origin": {"file": rel, "line": line, "kind": "c"}})
    offset = 0
    for number, line in enumerate(content.splitlines(keepends=True), 1):
        if not _STRING_LINE.match(line.rstrip("\r\n")):
            code = re.split(r"//|#|@", line, maxsplit=1)[0]
            for found in _PORY_TEXT.finditer(code):
                at = offset + found.start()
                if not any(start <= at < end for start, end in covered):
                    skipped.append({"file": rel, "line": number, "reason": "Poryscript text outside a plain format() call"})
                    break  # one note per line
        offset += len(line)
    return entries


def _apply_c(content: str, entry: dict, target: str) -> str | None:
    want, number = entry["origin"]["line"], entry["origin"].get("piece")
    macros = _PORY_CALL if entry["origin"]["file"].endswith(PORY_SUFFIX) else _C_CALL
    for call in _c_calls(content, macros):
        if not call.readable or call.split != (number is not None):
            continue
        if number is None:
            piece, line = call.pieces[0], _line_of(content, call.start)
        elif number <= len(call.pieces):
            piece = call.pieces[number - 1]
            line = _line_of(content, piece.start)
        else:
            continue
        if line == want and piece.text == entry["source"]:
            return content[:piece.start] + f'"{_escape(target)}"' + content[piece.end:]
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
