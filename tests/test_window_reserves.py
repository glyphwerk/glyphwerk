import pytest

from glyphwerk import l10n
from glyphwerk.codec.width import FontWidths
from glyphwerk.profile import GameProfile, PlaceholderSpec

FONTS = FontWidths({b: 6 for b in range(0xF7)} | {0xB0: 10}, {"FD01": 42, "default": 60})


def profile(**battle):
    window = {"max_line_px": 208, "max_lines": 2, "placeholders": "battle"} | battle
    return GameProfile.from_dict({
        "schema_version": 1, "profile_id": "synthetic",
        "windows": {"field": {"max_line_px": 208, "max_lines": 2}, "battle": window},
        "placeholders": {"battle": {
            "FD01": {"max_px": 50},
            "FD05": {"max_chars": 10, "char_px": 6},
            "FD0F": {"max_chars": 10, "char_px": 6, "prefix_px": 30},
            "FD16": {"max_chars": 12, "reserve_px": 4},
        }},
    })


def test_worst_px_takes_the_larger_bound_plus_prefix_and_reserve():
    assert PlaceholderSpec(max_chars=10).worst_px(12) == 120
    assert PlaceholderSpec(max_chars=10, char_px=6).worst_px(12) == 60
    assert PlaceholderSpec(max_px=71, max_chars=10, char_px=6).worst_px(12) == 71
    assert PlaceholderSpec(max_chars=10, char_px=6, prefix_px=30, reserve_px=4).worst_px(12) == 94


def test_widest_glyph_ignores_control_bytes():
    fonts = FontWidths({0x00: 6, 0xBB: 8, 0xFC: 40, 0xFF: 99})
    assert l10n.widest_glyph_px(fonts) == 8


def test_window_fonts_use_the_set_only_in_that_window():
    prof = profile()
    battle = l10n.window_fonts(prof, prof.windows["battle"], FONTS)
    assert battle.buffer_width(0x0F) == 90 and battle.buffer_width(0x05) == 60
    assert battle.buffer_width(0x01) == 50          # set overrides the field meaning of FD01
    assert battle.buffer_width(0x16) == 12 * 10 + 4  # widest glyph of the font (10 px) times 12, plus reserve
    assert battle.buffer_width(0x2A) == 60          # not in the set: buffer_max_px default
    assert l10n.window_fonts(prof, prof.windows["field"], FONTS) is FONTS


def test_line_fits_with_short_buffers_but_not_with_the_worst_case():
    prof = profile()
    text = "[#FD0F] used\\n" + "a" * 20 + " [#FD16]!"  # line 2: 21*6 + 124 + 6 = 256 px in battle
    field = l10n.check_entry({"id": "f", "source": text, "target": text, "window": "field"}, prof, FONTS)
    assert field == []  # 21*6 + 60 + 6 = 192 px with the default buffer width
    battle = l10n.check_entry({"id": "b", "source": text, "target": text, "window": "battle"}, prof, FONTS)
    assert [f.code for f in battle] == ["line-too-wide"]
    assert "256 px with worst-case placeholders > 208 px" in battle[0].message


def test_window_reserve_shrinks_the_limit():
    prof = profile(reserve_px=10)
    assert prof.windows["battle"].limit_px == 198
    text = "a" * 33  # 198 px
    assert l10n.check_entry({"id": "a", "source": text, "target": text, "window": "battle"}, prof, FONTS) == []
    text = "a" * 34  # 204 px: fits the window, not the reserve
    found = l10n.check_entry({"id": "a", "source": text, "target": text, "window": "battle"}, prof, FONTS)
    assert [f.code for f in found] == ["line-too-wide"]
    assert "> 198 px (208 px minus reserve 10)" in found[0].message


@pytest.mark.parametrize("change, message", [
    ({"windows": {"w": {"max_line_px": 100, "placeholders": "nope"}}}, "unknown placeholder set"),
    ({"windows": {"w": {"max_line_px": 100, "reserve_px": 100}}}, "smaller than max_line_px"),
    ({"windows": {"w": {"max_line_px": 100, "reserve_px": -1}}}, "reserve_px"),
    ({"placeholders": {"s": {"fd0f": {"max_px": 5}}}}, "uppercase hex"),
    ({"placeholders": {"s": {"FD0F": {"prefix_px": 5}}}}, "max_px or max_chars"),
    ({"placeholders": {"s": {"FD0F": {"max_px": 0}}}}, "max_px"),
    ({"placeholders": {"s": {"FD0F": {"max_chars": 3, "width": 1}}}}, "unknown fields"),
    ({"placeholders": {"s": {}}}, "non-empty"),
    ({"placeholders": []}, "named sets"),
])
def test_invalid_profiles_are_rejected(change, message):
    data = {"schema_version": 1, "profile_id": "x"} | change
    with pytest.raises(ValueError, match=message):
        GameProfile.from_dict(data)


def test_profiles_without_the_new_fields_behave_as_before():
    prof = GameProfile.from_dict({"schema_version": 1, "profile_id": "x",
                                  "windows": {"w": {"max_line_px": 30, "max_lines": 1}}})
    window = prof.windows["w"]
    assert (window.reserve_px, window.placeholders, window.limit_px) == (0, None, 30)
    found = l10n.check_entry({"id": "a", "source": "aaaaaa", "target": "aaaaaa", "window": "w"}, prof, FONTS)
    assert [f.message for f in found] == ["Page 1 line 1: 36 px > 30 px"]
