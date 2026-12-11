"""Texts of a decomp project, with the context a translator needs: which script shows a text and which person,
sign or trigger on which map runs that script.

Sources:

* ``data/**/*.inc`` - ``Label::`` followed by ``.string "..."`` lines (map scripts, ``data/text``, ``data/scripts``)
* ``data/**/*.pory`` - poryscript ``text Name { "..." }`` blocks and inline ``msgbox("...")`` strings
* ``src/strings.c`` - ``const u8 gText_X[] = _("...");``

Texts keep the decomp notation (``\\n``, ``\\l``, ``\\p``, ``{PLAYER}``, final ``$``). The pixel width per line is
measured with the project's own charmap and font (:mod:`glyphwerk.decomp.font`); a project without ``charmap.txt``
falls back to Glyphwerk's FireRed codec (:func:`width`).
"""

from __future__ import annotations

import re
from pathlib import Path

from glyphwerk.decomp import cparse

_LABEL = re.compile(r"^\s*([A-Za-z_][A-Za-z0-9_]*)::?\s*(?:@.*)?$")
_STRING = re.compile(r'^\s*\.string\s+"((?:[^"\\]|\\.)*)"\s*(?:@.*)?$')
_POR_BLOCK = re.compile(r"\b(script|text|movement|mart|mapscripts|raw)\s+([A-Za-z_]\w*)\s*(?:\((?:local|global)\))?\s*\{")
_INLINE_CALL = re.compile(r"\b(msgbox|message)\s*\(\s*(?:format\s*\()?\s*\"")
PLACEHOLDERS = {"{STR_VAR_1}": "{BUFFER1}", "{STR_VAR_2}": "{BUFFER2}", "{STR_VAR_3}": "{BUFFER3}",
                "{PLAYER}": "{PLAYER}", "{RIVAL}": "{RIVAL}"}
BOX_PX = 208


def _map_of(rel: str) -> str:
    parts = rel.replace("\\", "/").split("/")
    return parts[2] if len(parts) > 3 and parts[0] == "data" and parts[1] == "maps" else ""


def _new(label, text, rel, line, art) -> dict:
    return {"label": label, "text": text, "datei": rel, "zeile": line, "map": _map_of(rel), "art": art,
            "genutzt_von": [], "sprecher": []}


def scan_inc(text: str, rel: str) -> tuple[list[dict], dict[str, set[str]]]:
    """Texts and script references of one ``.inc`` file."""
    texts, refs = [], {}
    label, parts, part_line, n_in_label = None, [], 0, 0

    def flush():
        nonlocal parts, n_in_label
        if parts and label:
            n_in_label += 1
            name = label if n_in_label == 1 else f"{label}#{n_in_label}"
            texts.append(_new(name, "".join(parts), rel, part_line, "global" if not _map_of(rel) else "karte"))
        parts = []

    for no, line in enumerate(text.splitlines(), 1):
        m = _LABEL.match(line)
        if m:
            flush()
            label, n_in_label = m.group(1), 0
            continue
        s = _STRING.match(line)
        if s:
            if not parts:
                part_line = no
            parts.append(cparse.unescape(s.group(1)))
            if parts[-1].endswith("$") and not parts[-1].endswith("\\$"):
                flush()
            continue
        code = line.split("@")[0].strip()
        if not code:
            continue
        flush()
        if label and not code.startswith("."):
            words = cparse.identifiers(code)
            refs.setdefault(label, set()).update(words[1:])   # first word is the command
    flush()
    return texts, refs


def scan_pory(text: str, rel: str) -> tuple[list[dict], dict[str, set[str]]]:
    """Texts and script references of one poryscript file."""
    texts, refs = [], {}
    src = re.sub(r"#[^\n]*", "", text)   # poryscript line comments
    for m in _POR_BLOCK.finditer(src):
        close = cparse.match_close(src, m.end() - 1)
        if close < 0:
            continue
        kind, name, body = m.group(1), m.group(2), src[m.end():close]
        line = src.count("\n", 0, m.start()) + 1
        if kind == "text":
            texts.append(_new(name, "".join(cparse.unescape(p) for p in re.findall(r'"((?:[^"\\]|\\.)*)"', body)),
                              rel, line, "pory"))
        elif kind == "script":
            refs.setdefault(name, set()).update(cparse.identifiers(body))
            for k, c in enumerate(_INLINE_CALL.finditer(body), 1):
                q = body.index('"', c.end() - 1)
                strs = re.match(r'(\s*"((?:[^"\\]|\\.)*)")+', body[q:])
                inline = "".join(cparse.unescape(p) for p in re.findall(r'"((?:[^"\\]|\\.)*)"', strs.group(0) if strs else ""))
                tl = f"{name}:inline{k}"
                texts.append(_new(tl, inline, rel, line + body.count("\n", 0, q), "pory"))
                refs[name].add(tl)
    return texts, refs


def width(text: str) -> dict:
    """Pixel width per line (FireRed font) and whether a line is wider than the message box."""
    from glyphwerk.codec.width import lint_text
    t = text[:-1] if text.endswith("$") else text
    for k, v in PLACEHOLDERS.items():
        t = t.replace(k, v)
    none = {"px": None, "px_ohne_puffer": None, "zu_breit": False, "knapp": False, "unbekannt": []}
    try:
        rep = lint_text(t, max_line_px=BOX_PX)
        bare = lint_text(t, max_line_px=BOX_PX, expand_buffers=False)
    except Exception:  # an unknown control code: no measurement rather than a wrong one
        return none
    if rep.unencodable:
        return {**none, "unbekannt": sorted(set(rep.unencodable))[:8]}
    return {"px": rep.max_line_px, "px_ohne_puffer": bare.max_line_px, "zu_breit": bool(bare.overflow_lines),
            "knapp": bool(rep.overflow_lines) and not bare.overflow_lines, "unbekannt": []}


def read_texts(root: Path, owners: dict[str, list[dict]] | None = None, measure=None) -> dict:
    """All texts with users and speakers. ``owners`` = :func:`glyphwerk.decomp.maps.script_owners`.

    ``measure(text) -> {"px", "zu_breit", "unbekannt"}``, normally :meth:`glyphwerk.decomp.font.ProjectFont.width`;
    without it the FireRed codec of Glyphwerk measures (:func:`width`).
    """
    texts: list[dict] = []
    refs: dict[str, set[str]] = {}
    files = 0
    data = root / "data"
    for p in sorted(data.rglob("*.inc")) if data.is_dir() else []:
        rel = p.relative_to(root).as_posix()
        t, r = scan_inc(p.read_text(encoding="utf-8", errors="replace"), rel)
        texts += t
        for k, v in r.items():
            refs.setdefault(k, set()).update(v)
        files += 1
    for p in sorted(data.rglob("*.pory")) if data.is_dir() else []:
        rel = p.relative_to(root).as_posix()
        t, r = scan_pory(p.read_text(encoding="utf-8", errors="replace"), rel)
        texts += t
        for k, v in r.items():
            refs.setdefault(k, set()).update(v)
        files += 1
    sc = root / "src/strings.c"
    if sc.is_file():
        src = cparse.clean(sc.read_text(encoding="utf-8", errors="replace"))
        texts += [_new(k, v, "src/strings.c", line, "c") for k, (v, line) in cparse.string_decls(src).items()]
        files += 1
    by_label = {t["label"]: t for t in texts}
    for script, rs in refs.items():
        for r in rs:
            if r in by_label and script not in by_label[r]["genutzt_von"]:
                by_label[r]["genutzt_von"].append(script)
    for script, owns in (owners or {}).items():
        seen, frontier = {script}, [script]
        for _depth in range(6):     # follow goto/call a few steps: the person runs the script that shows the text
            nxt = []
            for s in frontier:
                for r in refs.get(s, ()):
                    if r in by_label:
                        sp = by_label[r]["sprecher"]
                        for o in owns:
                            if o not in sp:
                                sp.append(o)
                    elif r in refs and r not in seen:
                        seen.add(r)
                        nxt.append(r)
            frontier = nxt
    measure = measure or width
    for t in texts:
        t.update(measure(t["text"]))
        # Scripts show their texts in the message box. Texts only C code uses (menus, the FRLG help system, the
        # intro) have windows of their own, so they are measured but not judged against the message box.
        t["textfenster"] = bool(t["genutzt_von"]) or t["art"] in ("karte", "pory")
        if not t["textfenster"]:
            t["zu_breit"] = t["knapp"] = False
    return {"texts": texts, "dateien": files}
