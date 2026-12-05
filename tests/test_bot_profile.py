"""Tests for profile-driven mGBA harness headers and JSON WRAM key names (issue #19)."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from glyphwerk.bot.harness import build_header, wram_values, write_header
from glyphwerk.profile import GameProfile, load_profile

ROOT = Path(__file__).resolve().parents[1]


def _firered_data() -> dict:
    return json.loads((ROOT / "profiles" / "firered_bpre.json").read_text(encoding="utf-8"))


def test_firered_header_injects_documented_json_names() -> None:
    profile = load_profile(ROOT / "profiles" / "firered_bpre.json")
    header = build_header(profile, out_dir="bot-run")

    assert 'BOT_OUT = "bot-run/"' in header
    assert "BOT_WRAM = {" in header
    assert "save_block_1_ptr = 0x03005008" in header
    assert "battle_flags_addr = 0x03003529" in header
    assert "string_var4_addr = 0x02021D18" in header
    assert "base_flags_offset = 0x00000EE0" in header
    assert "ext_flags_addr" not in header  # null in the profile: keep the Lua fallback
    assert "ext_flags_size = 0x00000000" in header


def test_non_default_profile_values_reach_the_generated_header() -> None:
    data = _firered_data()
    data["wram_bpre"]["string_var4_addr"] = "0x02030000"
    data["wram_bpre"]["battle_flags_addr"] = "0x03004000"
    data["wram_bpre"]["base_flags_offset"] = "0x00001234"
    data["wram_bpre"]["ext_flags_addr"] = "0x02040000"
    data["wram_bpre"]["ext_flags_size"] = 64
    profile = GameProfile.from_dict(data)

    header = build_header(profile, out_dir="bot-run", frames=120, seconds=10)

    assert "string_var4_addr = 0x02030000" in header
    assert "battle_flags_addr = 0x03004000" in header
    assert "base_flags_offset = 0x00001234" in header
    assert "ext_flags_addr = 0x02040000" in header
    assert "ext_flags_size = 0x00000040" in header
    assert "string_var4_addr = 0x02021D18" not in header
    assert "BOT_FRAMES = 120" in header
    assert "BOT_SECONDS = 10" in header


def test_wram_values_rejects_unknown_keys_and_non_integers() -> None:
    data = _firered_data()
    data["wram_bpre"]["mystery_addr"] = "0x02000000"
    with pytest.raises(ValueError, match="Unknown wram_bpre key"):
        wram_values(GameProfile.from_dict(data))

    data = _firered_data()
    data["wram_bpre"]["base_flags_size"] = True
    with pytest.raises(ValueError, match="integer"):
        wram_values(GameProfile.from_dict(data))

    data = _firered_data()
    data["wram_bpre"]["base_flags_size"] = "not-hex"
    with pytest.raises(ValueError, match="not a valid integer"):
        wram_values(GameProfile.from_dict(data))


def test_header_escapes_strings_and_allows_empty_wram() -> None:
    data = _firered_data()
    data["wram_bpre"] = {}
    profile = GameProfile.from_dict(data)
    header = build_header(profile, out_dir='bot"run')
    assert 'BOT_OUT = "bot\\"run/"' in header
    assert "BOT_WRAM = {}" in header


def test_write_header_writes_lf_utf8_file(tmp_path) -> None:
    profile = load_profile(ROOT / "profiles" / "firered_bpre.json")
    target = tmp_path / "header.lua"
    start = tmp_path / "start.ss0"
    write_header(target, profile, out_dir=str(tmp_path / "bot"), frames=99, seconds=7, start=str(start))

    raw = target.read_bytes()
    assert b"\r\n" not in raw
    text = raw.decode("utf-8")
    assert "BOT_FRAMES = 99" in text
    assert "BOT_SECONDS = 7" in text
    assert f"BOT_START = {json.dumps(str(start))}" in text


def test_explorer_lua_uses_canonical_json_keys() -> None:
    lua = (ROOT / "glyphwerk" / "bot" / "explorer.lua").read_text(encoding="utf-8")
    assert "W.battle_flags_addr" in lua
    assert "W.string_var4_addr" in lua
    assert "W.base_flags_offset" in lua
