"""Text editing for people: no control codes, automatic line layout, straight into the running game.

The game wants ``\\n`` (second line), ``\\l`` (scroll one more line) and ``\\p`` (next box). People should not
have to know that. :func:`to_plain` turns a game text into plain prose (a box is a paragraph, boxes are
separated by an empty line), :func:`layout` turns prose back into game text with the breaks set by measuring
every word in the game font. Who wants to set the breaks by hand edits the game text directly ("Expertenmodus").

:func:`placement` decides where the new bytes go: in place when they fit, otherwise into free space of the ROM
with every pointer to the old text moved (the old text stays as it was).
"""
from __future__ import annotations

import re
import struct

from glyphwerk.codec.pcs import encode
from glyphwerk.codec.width import _get_default_fonts

BOX_PX = 208      # usable width of the standard message box (FireRed font)
BOX_LINES = 2     # visible lines of the standard message box
ROM = 0x08000000

_BREAK = re.compile(r"\\[nl]")


def to_plain(game: str) -> str:
    """Game text -> prose: boxes become paragraphs, line breaks inside a box become spaces."""
    boxes = game.split("\\p")
    paras = [re.sub(r" {2,}", " ", " ".join(part.strip() for part in _BREAK.split(b))).strip() for b in boxes]
    return "\n\n".join(paras)


def _width(fonts, s: str) -> int:
    raw, _ = encode(s)
    return fonts.measure_bytes(raw)[0] if raw else 0


def _wrap(words: list[str], fonts, max_px: int) -> list[str]:
    space = _width(fonts, " ")
    lines, cur, w = [], [], 0
    for word in words:
        ww = _width(fonts, word)
        if cur and w + space + ww > max_px:
            lines.append(" ".join(cur))
            cur, w = [word], ww
        else:
            w = w + (space if cur else 0) + ww
            cur.append(word)
    if cur:
        lines.append(" ".join(cur))
    return lines


def layout(plain: str, max_px: int = BOX_PX, box_lines: int = BOX_LINES) -> str:
    """Prose -> game text. An empty line starts a new box; a single line break is kept as a forced break."""
    fonts = _get_default_fonts()
    out_boxes = []
    for para in re.split(r"\n\s*\n", plain.strip()):
        lines: list[str] = []
        for hard in para.split("\n"):
            lines += _wrap(hard.split(), fonts, max_px) or [""]
        # first break of a box is \n, every further line scrolls (\l); more lines than the box holds is fine
        s = lines[0]
        for i, ln in enumerate(lines[1:], 1):
            s += ("\\n" if i < box_lines else "\\l") + ln
        out_boxes.append(s)
    return "\\p".join(out_boxes)


def from_plain(plain: str, current_game: str) -> str:
    """Prose -> game text, but an unchanged text keeps its breaks exactly as they were."""
    if plain.strip() == to_plain(current_game).strip():
        return current_game
    return layout(plain)


def check(game: str, max_px: int = BOX_PX) -> dict:
    """Widths per line, overflow and characters the game font cannot show."""
    fonts = _get_default_fonts()
    raw, bad = encode(game)
    widths = fonts.measure_bytes(raw)
    return {"zeilen": widths, "zu_breit": [i + 1 for i, w in enumerate(widths) if w > max_px],
            "nicht_darstellbar": sorted(set(bad)), "bytes": len(raw) + 1}


TEXT_OPS = (0x0F, 0x67)  # script commands that take a text: loadword <bank> <ptr> (msgbox), message <ptr>


def pointer_slots(rom: bytes, adr: int) -> list[int]:
    """Every pointer at ``adr``: 4-aligned words (tables, code) and the unaligned arguments of the script
    commands that load a text (``loadword 0, text`` behind ``msgbox``; ``message``)."""
    pat = struct.pack("<I", ROM + adr)
    out, i = [], rom.find(pat)
    while i >= 0:
        if i % 4 == 0 or (i >= 2 and rom[i - 2] == 0x0F and rom[i - 1] <= 3) or (i >= 1 and rom[i - 1] == 0x67):
            out.append(i)
        i = rom.find(pat, i + 1)
    return out


def find_free(rom: bytes, size: int, taken: list[tuple[int, int]], start_frac: float = 0.5) -> int:
    """Offset of ``size`` bytes of 0xFF (4-aligned, a few bytes of margin) not overlapping ``taken`` ranges."""
    need = size + 8
    run = b"\xff" * need
    i = rom.find(run, int(len(rom) * start_frac) // 4 * 4)
    while i >= 0:
        o = (i + 3) // 4 * 4 + 4  # keep the byte before free: it may end the data in front
        if rom[o:o + size] == b"\xff" * size and not any(o < b and a < o + size for a, b in taken):
            return o
        i = rom.find(run, i + 4)
    raise ValueError("kein freier Platz in der ROM für diesen Text")


def placement(rom: bytes, adr: int, end: int, new_raw: bytes, taken: list[tuple[int, int]]) -> list[dict]:
    """The byte changes that put ``new_raw`` (with terminator) in place of the text at ``adr``..``end``."""
    if len(new_raw) <= end - adr + 1:
        return [{"offset": adr, "bytes": new_raw.hex(), "orig": rom[adr:adr + len(new_raw)].hex()}]
    slots = pointer_slots(rom, adr)
    if not slots:
        raise ValueError("kein Zeiger auf diesen Text gefunden, Umzug nicht möglich")
    o = find_free(rom, len(new_raw), taken)
    parts = [{"offset": o, "bytes": new_raw.hex(), "orig": rom[o:o + len(new_raw)].hex()}]
    for s in slots:
        parts.append({"offset": s, "bytes": struct.pack("<I", ROM + o).hex(), "orig": rom[s:s + 4].hex()})
    return parts
