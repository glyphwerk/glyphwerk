import json
import unicodedata
from pathlib import Path

import pytest

from glyphwerk.profile import GameProfile, load_profile

PROFILES = Path(__file__).resolve().parents[1] / "profiles"


@pytest.mark.parametrize("filename, status, code", [
    ("firered_bpre.json", "verified", "BPRE"),
    ("emerald_bpee_template.json", "planning", "BPEE"),
    ("cfru_template.json", "planning", None),
    ("radicalred_v41_template.json", "planning", "BPRE"),
])
def test_game_profile_examples(filename, status, code):
    profile = load_profile(PROFILES / filename)
    assert profile.status == status and profile.rom_game_code == code
    assert profile.character_table == "gen3_pcs_western"
    assert "xse_script" in profile.pointer_kinds
    assert all(0 < spec.max_line_px <= 240 and spec.max_lines > 0 for spec in profile.windows.values())
    rom = bytes(0xAC) + (code or "XXXX").encode("ascii") + bytes(0x150)
    if status == "planning":
        assert profile.strcpy_addr is None and not profile.script_banks
        with pytest.raises(ValueError, match="planning profile"):
            profile.require_verified_rom(rom)
    else:
        profile.require_verified_rom(rom)
        with pytest.raises(ValueError, match="game code"):
            profile.require_verified_rom(bytes(len(rom)))


@pytest.mark.parametrize("language", ["ru", "zh-Hans"])
def test_language_example_budget_and_normalization(language):
    profile = json.loads((PROFILES / "languages" / f"{language}.json").read_text(encoding="utf-8"))
    assert profile["status"] == "planning" and profile["language_tag"] == language
    assert profile["unsupported_policy"] == "reject"
    assert all(unicodedata.is_normalized("NFC", text) for text in profile["first_probe"])
    font = profile["font"]
    bytes_per_glyph = (font.get("storage_tile_width_px", font["glyph_width_px"])
                       * font.get("storage_tile_height_px", font["glyph_height_px"]) * font["bits_per_pixel"] // 8)
    if language == "ru":
        assert len(set(profile["alphabet"])) == 66
        assert len(profile["alphabet"]) * bytes_per_glyph == profile["planned_incremental_bitmap_bytes"]
    else:
        assert bytes_per_glyph == profile["planned_bitmap_bytes_per_glyph"]


def _minimal_profile(**extra):
    data = {"schema_version": 1, "profile_id": "test", "status": "planning"}
    data.update(extra)
    return data


@pytest.mark.parametrize("windows, message", [
    ({"box": {"max_lines": 2}}, "needs max_line_px"),
    ({"box": {"max_line_px": 208, "max_lines": 0}}, "max_lines"),
    ({"box": {"max_line_px": 208, "reserve_px": -5}}, "reserve_px"),
    ({"box": {"max_line_px": 208, "reserve_px": 208}}, "reserve_px must be smaller"),
    ({"box": {"max_line_px": 241}}, "240 px"),
    ({"box": {"max_line_px": 208, "max_lines": 9}}, "exceeds 8"),
])
def test_window_spec_rejects_impossible_geometry(windows, message):
    with pytest.raises(ValueError, match=message):
        GameProfile.from_dict(_minimal_profile(windows=windows))


@pytest.mark.parametrize("value", [0, -1])
def test_buffer_max_px_must_be_positive(value):
    with pytest.raises(ValueError, match="buffer_max_px"):
        GameProfile.from_dict(_minimal_profile(buffer_max_px={"default": value}))


@pytest.mark.parametrize("banks, message", [
    ([["0x900000", "0x100000"]], "0 <= lo < hi"),
    ([["0x100000", "0x100000"]], "0 <= lo < hi"),
    ([["0x0", "0x2000001"]], "rom_max_size"),
    ([["0x0", "0x100"], ["0x80", "0x200"]], "overlap"),
])
def test_script_banks_reject_inverted_or_overlapping_ranges(banks, message):
    with pytest.raises(ValueError, match=message):
        GameProfile.from_dict(_minimal_profile(script_banks=banks))


@pytest.mark.parametrize("ranges, message", [
    ([["0x200", "0x100"]], "0 <= lo < hi"),
    ([["0x0", "0x3000000"]], "rom_max_size"),
    ([["0x200", "0x400"], ["0x300", "0x500"]], "overlap"),
])
def test_reserved_ranges_are_validated(ranges, message):
    profile = _minimal_profile(free_space={"reserved_ranges": ranges})
    with pytest.raises(ValueError, match=message):
        GameProfile.from_dict(profile)


def test_reserved_ranges_accept_adjacent_half_open_ranges():
    profile = GameProfile.from_dict(_minimal_profile(
        free_space={"reserved_ranges": [["0x200", "0x400"], ["0x400", "0x600"]]}
    ))
    assert profile.reserved_ranges == ((0x200, 0x400), (0x400, 0x600))
