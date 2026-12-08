"""Unit tests for glyphwerk.codec.pcs (lossless Gen-3 PCS codec)."""

from glyphwerk.codec.pcs import decode, encode


def test_german_umlauts_and_sharp_s_roundtrip():
    text = "Pokéball-Größe: ÄÖÜ äöüß!\\nZeile 2\\lScroll\\pAbsatz"
    raw, bad = encode(text)
    assert bad == []
    assert decode(raw) == text


def test_page_break_p_not_confused_with_pkmn():
    # \p followed by 'k' or 'n' MUST remain 0xFB + char, NEVER swallowed!
    raw_pk_word, bad1 = encode("Hallo\\pkönnen")
    assert bad1 == []
    assert raw_pk_word[5] == 0xFB
    assert decode(raw_pk_word) == "Hallo\\pkönnen"

    raw_pn_word, bad2 = encode("Hallo\\pnicht")
    assert bad2 == []
    assert raw_pn_word[5] == 0xFB
    assert decode(raw_pn_word) == "Hallo\\pnicht"

    # Exact \pk\mn ligature encodes to 0x53 0x54 and decodes back to it
    raw_lig, bad3 = encode("\\pk\\mn")
    assert bad3 == []
    assert raw_lig == b"\x53\x54"
    assert decode(raw_lig) == "\\pk\\mn"


def test_pkmn_ligature_inside_a_sentence_roundtrips():
    text = "Do what with this \\pk\\mn?"
    raw, bad = encode(text)
    assert bad == []
    assert raw == b"\xbe\xe3\x00\xeb\xdc\xd5\xe8\x00\xeb\xdd\xe8\xdc\x00\xe8\xdc\xdd\xe7\x00\x53\x54\xac"
    assert decode(raw) == text


def test_lone_0x53_is_still_an_unknown_byte():
    # Only the pair is the ligature; a stray 0x53 must stay a raw-byte escape
    # so no arbitrary binary is mistaken for text.
    assert decode(b"\x53") == "[#53]"
    assert decode(b"\x53\xbb") == "[#53]A"
    assert encode(decode(b"\x53\xbb"))[0] == b"\x53\xbb"


def test_control_codes_fc_fd_raw_roundtrip():
    text = "[#FC0106]Wichtig![#FC0108]\\nHallo [#FD01], [#FD04]!"
    raw, bad = encode(text)
    assert bad == []
    assert b"\xfc\x01\x06" in raw
    assert b"\xfd\x01" in raw
    assert decode(raw) == text


def test_unencodable_characters_reported():
    raw, bad = encode("Hallo 🚀 Welt")
    assert "🚀" in bad
    assert decode(raw) == "Hallo  Welt"


def test_western_romance_letters_roundtrip():
    """Every accented letter in the PCS table (issue #29) must round-trip losslessly."""
    text = "¿Señor? ¡Œuvre! À la française, già, niño"
    raw, bad = encode(text)
    assert bad == []
    assert decode(raw) == text
