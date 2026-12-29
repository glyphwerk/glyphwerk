"""Regressions from the second part of the core review."""
import pytest

from glyphwerk import decomp, workflow
from glyphwerk.bot.bot_profile import PartyLayoutSpec, StoryVarSpec
from glyphwerk.flow import is_screen
from glyphwerk.gates.pool_targets import check_pool_targets


def test_calls_in_comments_and_strings_are_not_text():
    source = """// _("Commented")
/* COMPOUND_STRING("Block") */
const char *a = "_(";
char q = '"'; const u8 gReal[] = _("Visible // yes");
"""
    calls = list(decomp._c_calls(source))
    assert [piece.text for call in calls for piece in call.pieces] == ["Visible // yes"]


def test_ligature_is_not_a_page_break():
    assert decomp._BREAK.split(r"A \pk\mn\pBye") == [r"A \pk\mn", r"\p", "Bye"]
    assert is_screen(r"The \pk\mn is rare.\nIt lives in grass.\nTrainers seek it.")
    assert not is_screen(r"One\nTwo\nThree\pFour")


def _roms(free, written):
    base = bytearray(64)
    base[0:4] = (0x08000008).to_bytes(4, "little")
    base[16 : 16 + free] = b"\xff" * free
    base[16 + free : 32] = b"\x01" * (16 - free)
    patched = bytearray(base)
    patched[0:4] = (0x08000010).to_bytes(4, "little")
    patched[16 : 16 + written] = b"\x55" * written
    return base, patched


def test_pool_target_must_not_run_into_live_data():
    assert check_pool_targets(*_roms(8, 8), [0], [(16, 32)]) == []
    assert [f.reason for f in check_pool_targets(*_roms(4, 6), [0], [(16, 32)])] == ["not_free"]


def test_block_rule_sees_every_line_of_a_script():
    rule = {"when": {"command": "^git push --force"}}
    assert workflow.matches(rule, command="cd repo\ngit push --force")
    assert not workflow.matches(rule, command="echo git push --force")


@pytest.mark.parametrize("address", [-1, 1 << 32])
def test_profile_addresses(address):
    with pytest.raises(ValueError):
        StoryVarSpec(name="sv", var_id=1, ram_addr=address)
    assert PartyLayoutSpec(party_addr="0x02024284", party_count_addr=0).party_addr == 0x02024284
