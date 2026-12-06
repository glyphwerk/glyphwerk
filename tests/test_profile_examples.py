import json
import unicodedata
from pathlib import Path

import pytest

from glyphwerk.profile import load_profile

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
