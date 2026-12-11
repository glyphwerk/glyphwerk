"""Language-specific Studio checks for Western Gen-3 text."""

import unicodedata

from glyphwerk.codec.pcs import CHAR_TO_PCS, FC_ARGS, PCS_BYTE_TO_CHAR, encode
from glyphwerk.codec.width import FontWidths

LANGUAGES = {
    "de": ("Deutsch", "ÄÖÜäöüß"),
    "en": ("English", ""),
    "fr": ("Français", "ÀÂÆÇÉÈÊËÎÏÔŒÙÛÜŸàâæçéèêëîïôœùûüÿ"),
    "es": ("Español", "ÁÉÍÑÓÚÜáéíñóúü¡¿"),
    "it": ("Italiano", "ÀÈÉÌÒÙàèéìòù"),
    "pl": ("Polski", "ĄĆĘŁŃÓŚŹŻąćęłńóśźż"),
    "pt-BR": ("Português (Brasil)", "ÁÂÃÀÇÉÊÍÓÔÕÚÜáâãàçéêíóôõúü"),
}
DEFAULT_LIMIT = 208


def presets() -> list[dict]:
    return [{"code": code, "label": name, "max_px": DEFAULT_LIMIT}
            for code, (name, _) in LANGUAGES.items()]


def find_font(rom: bytes) -> tuple[bytes, bytes] | None:
    for glyph, width in ((0x1FF300, 0x207300), (0x1FF370, 0x207370)):
        advances = rom[width:width + 256]
        tiles = rom[glyph:glyph + 256 * 64]
        if len(advances) == 256 and len(tiles) == 256 * 64 and sum(2 <= n <= 10 for n in advances) > 150:
            return tiles, advances
    return None


def has_ink(tiles: bytes, code: int) -> bool:
    # Studio's FireRed font renderer uses 2bpp values 1 and 2 as visible ink.
    return any(((octet ^ (octet >> 1)) & 0x55) != 0
               for octet in tiles[code * 64:(code + 1) * 64])


def glyph_codes(raw: bytes):
    offset = 0
    while offset < len(raw):
        code = raw[offset]
        if code == 0xFF:
            break
        if code == 0xFC:
            offset += 2 + FC_ARGS.get(raw[offset + 1] if offset + 1 < len(raw) else 0, 1)
        elif code in (0xFD, 0xF7, 0xF8, 0xF9):
            offset += 2
        else:
            if code in PCS_BYTE_TO_CHAR and code != 0:
                yield code
            offset += 1


def check(rom: bytes, locale: str, text: str, max_px: int = DEFAULT_LIMIT) -> dict:
    if locale not in LANGUAGES or not 1 <= max_px <= 240 or len(text) > 2000:
        raise ValueError("Sprache, Textlänge oder Feldbreite ungültig.")
    source = find_font(rom)
    characters = LANGUAGES[locale][1]
    reference = FontWidths.load()
    text = unicodedata.normalize("NFC", text).replace("\r\n", "\n").replace("\n", r"\n")
    raw, unencodable = encode(text)
    unencoded_preset = [char for char in characters if char not in CHAR_TO_PCS]
    missing_preset = []
    missing_text = []
    if source:
        tiles, advances = source
        font = FontWidths(dict(enumerate(advances)), reference.buffer_max_px)
        missing_preset = [char for char in characters
                          if char in CHAR_TO_PCS and not has_ink(tiles, CHAR_TO_PCS[char])]
        missing_text = sorted({PCS_BYTE_TO_CHAR[code] for code in glyph_codes(raw)
                               if not has_ink(tiles, code)})
    else:
        font = reference
    widths = font.measure_bytes(raw)
    return {"font": "rom" if source else "reference", "max_px": max_px, "widths": widths,
            "overflow": [i for i, width in enumerate(widths, 1) if width > max_px],
            "unencodable": sorted(set(unencodable)), "empty_glyphs": missing_text,
            "preset_unencodable": unencoded_preset, "preset_empty_glyphs": missing_preset}


def glossary_template(locale: str) -> str:
    if locale not in LANGUAGES:
        raise ValueError("Unbekannte Sprache.")
    return f"source,translation_{locale},context,notes\r\n"
