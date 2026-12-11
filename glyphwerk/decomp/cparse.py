"""A small reader for the C data files of the pret decompilations (no compiler, no preprocessor).

It understands what those files are made of: designated initializers (``[ITEM_X] = { .name = ..., .price = 300 }``),
string macros (``_("...")``, ``COMPOUND_STRING(...)``, ``ITEM_NAME(...)``), adjacent string literals, numbers, and
``static const u8 sName[] = _("...");`` declarations. Anything else (expressions, macros with arguments) is kept as
its source text, so nothing is lost or guessed.

Texts keep the decomp notation: ``\\n``, ``\\l``, ``\\p`` and ``{PLAYER}`` stay as written; only ``\\"`` and ``\\\\``
are unescaped.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

STRING_MACROS = ("_", "COMPOUND_STRING", "ITEM_NAME", "TRAINER_NAME", "MOVE_NAME")


def strip_comments(src: str) -> str:
    """Remove // and /* */ comments, keep string and char literals and line numbers intact."""
    out, i, n = [], 0, len(src)
    while i < n:
        c = src[i]
        if c in "\"'":
            j = i + 1
            while j < n and src[j] != c:
                j += 2 if src[j] == "\\" else 1
            out.append(src[i:j + 1])
            i = j + 1
        elif src.startswith("//", i):
            j = src.find("\n", i)
            i = n if j < 0 else j
        elif src.startswith("/*", i):
            j = src.find("*/", i + 2)
            j = n if j < 0 else j + 2
            out.append("\n" * src.count("\n", i, j))
            i = j
        else:
            out.append(c)
            i += 1
    return "".join(out)


_FALSE_COND = re.compile(r"^#\s*if\s+(?:0|FALSE)\s*$")


def strip_preprocessor(src: str) -> str:
    """Blank out preprocessor lines and keep one branch of every ``#if``, so the braces stay balanced.

    pokeemerald-expansion puts ``#if`` / ``#else`` inside data tables (one description line per generation, prices by
    config). Each branch is valid C on its own; the first one is kept (``#if 0`` / ``#if FALSE`` keeps the ``#else``).
    Line numbers stay the same, because every removed line becomes an empty one.
    """
    out = []
    frames = []        # per open #if: [keeping_now, a_branch_was_taken]
    cont = False       # inside a directive that continues with a trailing backslash
    for line in src.split("\n"):
        s = line.lstrip()
        if cont:
            cont = line.rstrip().endswith("\\")
            out.append("")
            continue
        if s.startswith("#"):
            d = re.sub(r"^#\s*", "#", s.rstrip())
            word = re.match(r"#(\w*)", d).group(1)
            parent = all(f[0] for f in frames)
            if word in ("if", "ifdef", "ifndef"):
                keep = parent and not _FALSE_COND.match(d)
                frames.append([keep, keep])
            elif word in ("elif", "else") and frames:
                f = frames.pop()
                parent = all(g[0] for g in frames)
                take = parent and not f[1] and (word == "else" or not _FALSE_COND.match("#if" + d[5:]))
                frames.append([take, f[1] or take])
            elif word == "endif" and frames:
                frames.pop()
            cont = line.rstrip().endswith("\\")
            out.append("")
            continue
        out.append(line if all(f[0] for f in frames) else "")
    return "\n".join(out)


def clean(src: str) -> str:
    """Comments and preprocessor lines removed (see :func:`strip_comments`, :func:`strip_preprocessor`)."""
    return strip_preprocessor(strip_comments(src))


def match_close(src: str, start: int) -> int:
    """Index of the bracket that closes the one at ``start`` (``{``, ``(`` or ``[``), skipping strings; -1 if none."""
    pairs = {"{": "}", "(": ")", "[": "]"}
    stack = [pairs[src[start]]]
    i = start + 1
    while i < len(src):
        c = src[i]
        if c == '"':
            j = i + 1
            while j < len(src) and src[j] != '"':
                j += 2 if src[j] == "\\" else 1
            i = j + 1
            continue
        if c in pairs:
            stack.append(pairs[c])
        elif c in ")]}":
            if not stack or c != stack[-1]:
                return -1
            stack.pop()
            if not stack:
                return i
        i += 1
    return -1


def split_top(src: str, sep: str = ",") -> list[str]:
    """Split at ``sep`` outside brackets and strings; empty pieces are dropped."""
    parts, depth, cur, i = [], 0, [], 0
    while i < len(src):
        c = src[i]
        if c == '"':
            j = i + 1
            while j < len(src) and src[j] != '"':
                j += 2 if src[j] == "\\" else 1
            cur.append(src[i:j + 1])
            i = j + 1
            continue
        if c in "([{":
            depth += 1
        elif c in ")]}":
            depth -= 1
        if c == sep and depth == 0:
            parts.append("".join(cur).strip())
            cur = []
        else:
            cur.append(c)
        i += 1
    parts.append("".join(cur).strip())
    return [p for p in parts if p]


_STR = re.compile(r'"((?:[^"\\]|\\.)*)"')


def unescape(s: str) -> str:
    return s.replace('\\"', '"').replace("\\\\", "\\")


def string_value(expr: str) -> str | None:
    """The text of a string expression (``_("a" "b")``, ``COMPOUND_STRING(...)``, ``"..."``), else None."""
    e = expr.strip()
    m = re.fullmatch(r"(\w+)\s*\((.*)\)", e, re.S)
    if m and m.group(1) in STRING_MACROS:
        e = m.group(2).strip()
    if not e.startswith('"'):
        return None
    rest = _STR.sub("", e).strip()
    if rest:
        return None
    return "".join(unescape(p) for p in _STR.findall(e))


def value(expr: str):
    """int for plain numbers, str for strings, the source text for everything else."""
    e = expr.strip()
    s = string_value(e)
    if s is not None:
        return s
    if re.fullmatch(r"-?(0[xX][0-9A-Fa-f]+|\d+)", e):
        return int(e, 0)
    if e in ("TRUE", "FALSE"):
        return e == "TRUE"
    return e


@dataclass
class Entry:
    key: str          # the designator, e.g. ITEM_POTION, or the index for positional entries
    fields: dict      # field name -> raw source text
    line: int         # 1-based line of the designator

    def get(self, name: str, default=None):
        return value(self.fields[name]) if name in self.fields else default

    def raw(self, name: str) -> str:
        return self.fields.get(name, "")


def fields_of(body: str) -> dict:
    """``.a = 1, .b = { ... }, .c = _("x")`` -> {"a": "1", "b": "{ ... }", "c": '_("x")'}."""
    out = {}
    for part in split_top(body):
        m = re.match(r"\.(\w+)\s*=\s*(.*)\Z", part, re.S)
        if m:
            out[m.group(1)] = m.group(2).strip()
    return out


_DESIG = re.compile(r"\[\s*([A-Za-z_][A-Za-z0-9_]*(?:\s*[+-]\s*\w+)?)\s*\]\s*=\s*\{")


def designated(src: str, start: int = 0, end: int | None = None) -> list[Entry]:
    """Every ``[KEY] = { .field = ... }`` block in ``src[start:end]`` (top level of that range)."""
    end = len(src) if end is None else end
    out, pos = [], start
    while True:
        m = _DESIG.search(src, pos, end)
        if not m:
            break
        close = match_close(src, m.end() - 1)
        if close < 0 or close > end:
            break
        out.append(Entry(re.sub(r"\s+", "", m.group(1)), fields_of(src[m.end():close]),
                         src.count("\n", 0, m.start()) + 1))
        pos = close + 1
    return out


def array_blocks(src: str, name_pattern: str = r"\w+") -> dict[str, tuple[int, int, int]]:
    """``<type> NAME[] = { ... };`` arrays: name -> (body start, body end, line)."""
    out = {}
    for m in re.finditer(r"(?:static\s+)?(?:const\s+)?(?:struct\s+)?\w+\s+(" + name_pattern + r")\s*\[[^\]]*\]\s*=\s*\{",
                         src):
        close = match_close(src, m.end() - 1)
        if close > 0:
            out[m.group(1)] = (m.end(), close, src.count("\n", 0, m.start()) + 1)
    return out


def positional(body: str) -> list[dict]:
    """``{ .a = 1 }, { .a = 2 }`` -> [{"a": "1"}, {"a": "2"}] (the party arrays of the decomps)."""
    out = []
    for part in split_top(body):
        p = part.strip()
        if p.startswith("{") and p.endswith("}"):
            out.append(fields_of(p[1:-1]))
    return out


_U8 = re.compile(r"(?:static\s+)?(?:const\s+)?u8\s+(\w+)\s*\[\s*\w*\s*\]\s*=\s*")


def string_decls(src: str) -> dict[str, tuple[str, int]]:
    """``const u8 sFoo[] = _("...");`` -> {"sFoo": (text, line)}."""
    out = {}
    for m in _U8.finditer(src):
        semi = m.end()
        depth = 0
        while semi < len(src):
            c = src[semi]
            if c == '"':
                j = semi + 1
                while j < len(src) and src[j] != '"':
                    j += 2 if src[j] == "\\" else 1
                semi = j + 1
                continue
            if c in "([{":
                depth += 1
            elif c in ")]}":
                depth -= 1
            elif c == ";" and depth == 0:
                break
            semi += 1
        s = string_value(src[m.end():semi])
        if s is not None:
            out[m.group(1)] = (s, src.count("\n", 0, m.start()) + 1)
    return out


def identifiers(expr: str) -> list[str]:
    return re.findall(r"\b[A-Za-z_][A-Za-z0-9_]*\b", _STR.sub("", expr))
