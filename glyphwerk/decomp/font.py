"""Line widths measured with the project's own character map and font.

A decomp project carries everything for an exact measurement:

* ``charmap.txt`` - how the build turns text into bytes (``'A' = BB``, ``PLAYER = FD 01``, ``COLOR = FC 01``,
  ``'\\n' = FE``). Glyphwerk encodes each text the same way.
* ``src/fonts.c`` - ``gFontNormalLatinGlyphWidths[]``, the width of every glyph of the message font (pokeemerald and
  pokeemerald-expansion). pokefirered builds its widths from binary font files, so for it Glyphwerk's own FireRed
  table is used, which is the same font.

The bytes are then measured with :class:`glyphwerk.codec.width.FontWidths`, the measurement Glyphwerk uses for ROMs
(line breaks, control codes with arguments, name buffers counted at their longest). The text box is 27 tiles wide in
Emerald (216 px) and 26 tiles in FireRed (208 px), as in the standard message window of both games.
"""

from __future__ import annotations

import re
from pathlib import Path

from glyphwerk.codec.pcs import FC_ARGS
from glyphwerk.codec.width import FontWidths
from glyphwerk.decomp import cparse

_HEX = r"([0-9A-Fa-f]{2}(?:[ \t]+[0-9A-Fa-f]{2})*)"
_CHAR = re.compile(r"^'((?:[^'\\]|\\.)+)'\s*=\s*" + _HEX)
_NAME = re.compile(r"^([A-Za-z_]\w*)\s*=\s*" + _HEX)
_NUM = re.compile(r"\d+|0x[0-9A-Fa-f]+")
_OTHER_FONT = re.compile(r"\{FONT_(?!NORMAL\b)\w+\}|\{FONT \w+\}")
BOX_PX = {"pokeemerald": 216, "pokeemerald-expansion": 216, "pokefirered": 208}
WIDTH_TABLE = "gFontNormalLatinGlyphWidths"


def read_charmap(path: Path) -> tuple[dict[str, bytes], dict[str, bytes]]:
    """(characters, names) of a ``charmap.txt``."""
    chars: dict[str, bytes] = {}
    names: dict[str, bytes] = {}
    for line in Path(path).read_text(encoding="utf-8", errors="replace").splitlines():
        s = line.strip()
        m = _CHAR.match(s)
        if m:
            chars.setdefault(m.group(1), bytes.fromhex(m.group(2)))
            continue
        m = _NAME.match(s)
        if m:
            names.setdefault(m.group(1), bytes.fromhex(m.group(2)))
    if "\\'" in chars:                     # written as ' in .string texts
        chars.setdefault("'", chars["\\'"])
    return chars, names


def read_widths(root: Path) -> dict[int, int] | None:
    """Glyph widths of the message font from ``src/fonts.c``; None if the project has no such table."""
    p = Path(root) / "src" / "fonts.c"
    if not p.is_file():
        return None
    src = cparse.clean(p.read_text(encoding="utf-8", errors="replace"))
    block = cparse.array_blocks(src, WIDTH_TABLE).get(WIDTH_TABLE)
    if not block:
        return None
    vals = [cparse.value(x.strip()) for x in cparse.split_top(src[block[0]:block[1]]) if x.strip()]
    if len(vals) < 0xF0 or not all(isinstance(v, int) for v in vals):
        return None
    return {i: v for i, v in enumerate(vals[:0x100])}


class ProjectFont:
    """Encodes decomp text with the project's charmap and measures it with the project's font."""

    def __init__(self, root: Path, kind: str):
        root = Path(root)
        cm = root / "charmap.txt"
        self.chars, self.names = read_charmap(cm) if cm.is_file() else ({}, {})
        base = FontWidths.load()
        widths = read_widths(root)
        self.fonts = FontWidths(widths, base.buffer_max_px) if widths else base
        self.box_px = BOX_PX.get(kind, 208)
        self.usable = bool(self.chars)
        self.quelle = {"zeichen": "charmap.txt" if self.chars else "",
                       "breiten": f"src/fonts.c ({WIDTH_TABLE})" if widths else "Glyphwerk (FireRed-Schrift)",
                       "fenster_px": self.box_px}

    def encode(self, text: str) -> tuple[bytes, list[str]]:
        """Bytes as the build would write them, and the characters or codes the charmap does not know."""
        out, bad, i, n = bytearray(), [], 0, len(text)
        while i < n:
            c = text[i]
            if c == "{":
                j = text.find("}", i)
                if j < 0:
                    bad.append("{")
                    i += 1
                    continue
                words = text[i + 1:j].split()
                first = self.names.get(words[0]) if words else None
                if first is None:
                    bad.append("{" + (words[0] if words else "") + "}")
                elif first[0] == 0xFC and len(first) >= 2:
                    # a control code: its arguments only take room in the byte stream, never on the line
                    out += first[:2] + bytes(FC_ARGS.get(first[1], 1))
                else:
                    out += first
                    for w in words[1:]:
                        if w in self.names:
                            out += self.names[w]
                        elif _NUM.fullmatch(w):
                            out.append((int(w, 16) if w[:2].lower() == "0x" else int(w)) & 0xFF)
                i = j + 1
                continue
            if c == "\\" and text[i:i + 2] in self.chars:
                out += self.chars[text[i:i + 2]]
                i += 2
                continue
            b = self.chars.get(c)
            if b is None:
                bad.append(c)
            else:
                out += b
            i += 1
        return bytes(out), bad

    def width(self, text: str) -> dict:
        """Widest line against the message box.

        ``px`` counts name and number buffers at their longest, ``px_ohne_puffer`` without them. ``zu_breit``: the
        line overflows whatever the buffers hold. ``knapp``: it overflows only with long buffer contents (a long
        player name, a big number). ``unbekannt``: codes the charmap does not know; then nothing is measured.
        """
        t = text[:-1] if text.endswith("$") else text
        raw, bad = self.encode(t)
        bad += sorted(set(_OTHER_FONT.findall(t)))     # another font has other widths: no guess
        if bad:
            return {"px": None, "px_ohne_puffer": None, "zu_breit": False, "knapp": False,
                    "unbekannt": sorted(set(bad))[:8]}
        px = max(self.fonts.measure_bytes(raw) or [0])
        bare = max(self.fonts.measure_bytes(raw, expand_buffers=False) or [0])
        return {"px": px, "px_ohne_puffer": bare, "zu_breit": bare > self.box_px,
                "knapp": px > self.box_px >= bare, "unbekannt": []}
