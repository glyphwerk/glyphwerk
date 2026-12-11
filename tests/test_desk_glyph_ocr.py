import pytest

from glyphwerk.desk.glyph_ocr import band_text, native_pixels, read_dialog


def test_exact_columns_keep_glyph_order():
    patterns = {1: {(1, 3): "A"}, 2: {(2, 1): "B"}, 4: {(4, 3): "C"}}
    assert band_text([0, 1, 3, 0, 2, 1, 4, 3, 0], patterns, 1)[1] == "A BC"


@pytest.mark.parametrize("scale", [1, 2, 3, 4])
def test_scale_detection_and_rejection_of_interpolation(scale):
    screen = bytes([255, 255, 255, 255]) * (240 * 160 * scale * scale)
    result, rows = native_pixels(240 * scale, 160 * scale, screen)
    assert result == scale and rows[0][0] == b"\xff\xff\xff"
    if scale > 1:
        altered = bytearray(screen)
        altered[4] = 100
        with pytest.raises(ValueError, match="geglättet"):
            native_pixels(240 * scale, 160 * scale, bytes(altered))


def test_unrecognized_font_is_not_reported_as_empty_ocr():
    with pytest.raises(ValueError, match="FireRed-Dialogschrift"):
        read_dialog(bytes(200), [], bytes(240 * 160 * 4), 240, 160)
