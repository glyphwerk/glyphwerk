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
_PAGE_BREAK = re.compile(r"\\p(?!k\\mn)")  # ``\\pk\\mn`` is the PKMN ligature, not a page
_BREAKS_ARE_CONTENT = re.compile(r"\\[nlp]\\[nlp]|\\[nlp] |  |^ |^\\[nlp]|\\[nlp]$")


def is_fixed(text: str) -> bool:
    """True if the line breaks are part of the content and must not be moved."""
    if _BREAKS_ARE_CONTENT.search(text):
        return True
    return "\\l" not in text and any(page.count("\\n") > 1 for page in _PAGE_BREAK.split(text))


def to_flow(text: str) -> str:
    """Line breaks become spaces, page breaks become ``¶``; a word split at a line end is joined again."""
    text = re.sub(r"(?<=\w-)\\[nl](?=\w)", "", text)
    return f" {PAGE} ".join(" ".join(_BREAK.sub(" ", page).split()) for page in _PAGE_BREAK.split(text))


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


def is_screen(text: str) -> bool:
    """True for one page in a window that does not scroll: descriptions, Pokédex entries, info pages."""
    if "\\l" in text or _PAGE_BREAK.search(text) or text.count("\\n") < 2:
        return False
    return not re.search(r"  |^ |\\n $|\\n [^\\]", text)


def box(source: str, fonts: FontWidths) -> tuple[int, int]:
    """Widest line in pixels and number of lines: the room a fixed page is known to have."""
    lines = source.split("\\n")
    return max(_width(line, fonts) for line in lines), len(lines)


def refit(text: str, fonts: FontWidths, max_px: int, max_lines: int) -> str | None:
    """Break a fixed page again for its window, blank lines kept; ``None`` if it needs shorter wording."""
    if all(_width(line, fonts) <= max_px for line in text.split("\\n")) and text.count("\\n") < max_lines:
        return text
    paragraphs = []
    for paragraph in re.split(r"(?:\\n *){2,}", text.strip()):
        broken = from_flow(to_flow(paragraph), fonts, max_px).replace("\\l", "\\n")
        if any(_width(line, fonts) > max_px for line in broken.split("\\n")):
            return None
        paragraphs.append(broken)
    result = "\\n\\n".join(paragraphs)
    return result if result.count("\\n") < max_lines else None


def _width(line: str, fonts: FontWidths) -> int:
    return max(fonts.measure_bytes(encode(line)[0]), default=0)
