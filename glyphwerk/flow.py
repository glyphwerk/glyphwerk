"""Running text for translators and models, line breaks by measured width.

A game line such as ``Hello there!\\nHow are\\lyou?\\pBye.`` mixes language with layout. People and models translate
better without the layout, and they cannot measure pixels. ``to_flow`` takes the layout out and keeps pages as
``¶``; ``from_flow`` breaks the finished translation again for the real font.

Texts whose breaks are content (lists, screens, indented lines) are reported by ``is_fixed`` and stay untouched.
"""
from __future__ import annotations

import re

from glyphwerk.codec.pcs import encode
from glyphwerk.codec.width import FontWidths

PAGE = "¶"
_BREAK = re.compile(r"\\[nl]")
_BREAKS_ARE_CONTENT = re.compile(r"\\[nlp]\\[nlp]|\\[nlp] |  |^ |^\\[nlp]|\\[nlp]$")


def is_fixed(text: str) -> bool:
    """True if the line breaks are part of the content and must not be moved."""
    if _BREAKS_ARE_CONTENT.search(text):
        return True
    return "\\l" not in text and any(page.count("\\n") > 1 for page in text.split("\\p"))


def to_flow(text: str) -> str:
    """Line breaks become spaces, page breaks become ``¶``; a word split at a line end is joined again."""
    text = re.sub(r"(?<=\w-)\\[nl](?=\w)", "", text)
    return f" {PAGE} ".join(" ".join(_BREAK.sub(" ", page).split()) for page in text.split("\\p"))


def from_flow(text: str, fonts: FontWidths, max_px: int) -> str:
    """Break running text into lines of at most ``max_px`` pixels: first ``\\n``, then ``\\l``, pages ``\\p``.

    A single word wider than the window gets its own line; ``l10n check`` reports it.
    """
    pages = []
    for page in text.split(PAGE):
        lines: list[str] = []
        for word in page.split():
            if lines and _width(f"{lines[-1]} {word}", fonts) <= max_px:
                lines[-1] += " " + word
            else:
                lines.append(word)
        if lines:
            pages.append("\\l".join(["\\n".join(lines[:2]), *lines[2:]]))
    return "\\p".join(pages)


def _width(line: str, fonts: FontWidths) -> int:
    return max(fonts.measure_bytes(encode(line)[0]), default=0)
