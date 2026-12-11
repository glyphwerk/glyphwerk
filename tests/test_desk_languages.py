from glyphwerk.codec.pcs import CHAR_TO_PCS
from glyphwerk.desk.languages import check, glossary_template, presets


def test_preset_distinguishes_reference_from_real_rom():
    assert {row["code"] for row in presets()} == {"de", "en", "fr", "es", "it", "pl", "pt-BR"}
    result = check(b"", "pl", "Łódź")
    assert result["font"] == "reference"
    assert result["unencodable"] == ["Ł", "ź"]
    assert result["empty_glyphs"] == []
    assert "translation_pt-BR" in glossary_template("pt-BR")


def test_present_and_missing_glyphs_and_custom_width():
    rom = bytearray(0x207400)
    glyph, advance = 0x1FF300, 0x207300
    rom[advance:advance + 256] = bytes([9]) * 256
    rom[glyph + 64 * CHAR_TO_PCS["ñ"]] = 1
    result = check(bytes(rom), "es", "ñA\nñ", 16)
    assert result["font"] == "rom"
    assert result["widths"] == [18, 9]
    assert result["overflow"] == [1]
    assert result["empty_glyphs"] == ["A"]
