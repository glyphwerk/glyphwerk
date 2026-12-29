"""Regression tests for defects found in a review of the whole core. Every one failed before its fix."""
import json
import struct

import pytest
import test_bot_live as world

from glyphwerk import ai, atlas
from glyphwerk.bot.live import IWRAM_BASE, MemoryDump, read_live_map
from glyphwerk.bot.navigator import BattleProbe, probe_direction
from glyphwerk.bot.router import WorldGraph


@pytest.mark.parametrize("url, local", [
    ("http://127.0.0.1:11434", True), ("http://127.8.0.1:11434", True), ("http://localhost:1", True),
    ("http://[::1]:1", True), ("http://127.0.0.1.example.com:11434", False), ("http://127.example.com", False)])
def test_only_real_loopback_addresses_are_local(url, local):
    assert ai._is_loopback(url) is local


@pytest.mark.parametrize("answer", [{"choices": []}, {"choices": [{"message": {"content": None}}]}, {}])
def test_an_empty_answer_moves_on_to_the_next_provider(answer):
    config = {"providers": {"a": {"kind": "openai", "model": "a"}, "b": {"kind": "openai", "model": "b"}},
              "roles": {"translate": ["a", "b"]}}

    def caller(spec, prompt, *, system):
        return "[]" if spec["model"] == "b" else answer["choices"][0]["message"]["content"]

    router = ai.Router(config, "translate", ai.Budget(), caller=caller)
    assert router.call("s", "p")[0] == "b"
    assert router._busy["a"] == 0


@pytest.mark.parametrize("name", ["my atlas.db", "a#1.db", "50%20.db"])
def test_read_only_atlas_opens_with_special_characters(tmp_path, name):
    atlas.init(tmp_path / name, project="demo", name="Demo", target_language="de", base_game="BPRE").close()
    atlas.connect(tmp_path / name, readonly=True).close()


def _two_texts(tmp_path):
    conn = atlas.init(tmp_path / "links.db", project="demo", name="Demo", target_language="de", base_game="BPRE")
    atlas.import_rom(conn, "demo", bytes(0x400), label="EN", role="base")
    atlas.import_jsonl(conn, "demo", [json.dumps(
        {"table": "text", "rom": "EN", "address": a, "source": "Hi!", "target": "Hallo!", "status": "reviewed"})
        for a in (0x100, 0x140)])
    return conn


def test_import_skips_a_duplicate_link_but_reports_an_invalid_one(tmp_path):
    conn = _two_texts(tmp_path)
    ends = {"table": "text_link", "from": {"rom": "EN", "address": "0x100"}, "to": {"rom": "EN", "address": "0x140"}}
    with pytest.raises(atlas.AtlasError):
        atlas.import_jsonl(conn, "demo", [json.dumps({**ends, "method": "bogus"})])
    for _ in range(2):
        atlas.import_jsonl(conn, "demo", [json.dumps({**ends, "method": "exact"})])
    assert conn.execute("SELECT count(*) FROM text_link").fetchone()[0] == 1
    conn.close()


def test_check_lists_reviewed_lines_without_any_context(tmp_path):
    conn = _two_texts(tmp_path)
    missing = atlas.check(conn, "demo")["missing_context"]
    assert [m["address"] for m in missing] == ["0x0000100", "0x0000140"]
    conn.close()


def test_trainer_sight_is_the_second_halfword():
    dump = world._make_dump()
    rom = bytearray(dump.rom)
    struct.pack_into("<HH", rom, world._off(world.OBJECTS) + 12, 1, 5)
    trainer = read_live_map(MemoryDump(rom=bytes(rom), ewram=dump.ewram, iwram=dump.iwram)).objects[0]
    assert (trainer.trainer_type, trainer.trainer_sight) == (1, 5)


def test_header_in_iwram():
    dump = world._make_dump()
    iwram = dump.ewram[world.HEADER_OFF:world.HEADER_OFF + 16] + bytes(0x100)
    live = read_live_map(MemoryDump(rom=dump.rom, ewram=bytes(0x1000), iwram=iwram))
    assert (live.header_addr, live.width, live.height) == (IWRAM_BASE, 5, 4)


def test_warp_outside_the_map_is_reported():
    dump = world._make_dump()
    rom = bytearray(dump.rom)
    struct.pack_into("<hh", rom, world._off(world.WARPS), -1, 0)
    live = read_live_map(MemoryDump(rom=bytes(rom), ewram=dump.ewram, iwram=dump.iwram))
    assert live.warps[0].metatile is None
    assert live.issues == ["warp 0 at (-1,0): outside the 5x4 map"]


def test_nobody_walks_through_a_person_on_a_door():
    maps = {(1, 1): ["..."], (1, 2): ["."]}
    door = {(1, 1, 1, 0): (1, 2, 0, 0)}
    assert WorldGraph(maps, warps=door).find_path((1, 1, 0, 0), (1, 2, 0, 0))
    assert WorldGraph(maps, warps=door, npc_flags={(1, 1, 1, 0): [0]}).find_path((1, 1, 0, 0), (1, 2, 0, 0)) is None


def _tap(cursor, direction):
    if direction in ("up", "down"):
        return cursor % 2 + (2 if direction == "down" else 0)
    return cursor // 2 * 2 + (1 if direction == "right" else 0)


def test_probe_tells_both_menus_apart_unless_the_cursors_are_diagonal():
    for action in range(4):
        for move in range(4):
            if action // 2 != move // 2 and action % 2 != move % 2:
                continue
            tap = probe_direction(action, move)
            assert BattleProbe(action, move, _tap(action, tap), move, tap).screen == "action"
            assert BattleProbe(action, move, action, _tap(move, tap), tap).screen == "moves"
