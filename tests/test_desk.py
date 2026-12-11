"""Glyphwerk desk: everything that works without an emulator or a real ROM, on synthetic data."""

import json
import struct

import pytest

from glyphwerk.codec.pcs import encode
from glyphwerk.desk import cheats, hackprofile, maps, saves, tables
from glyphwerk.desk.content import string_end


# ---------------------------------------------------------------- cheats
def test_raw_and_codebreaker():
    ops, fmt = cheats.parse_any("02024000:63")
    assert fmt == "raw" and ops[0].kind == "write8" and ops[0].addr == 0x02024000 and ops[0].value == 0x63
    ops, fmt = cheats.parse_any("820257BC 423F\n820257BE 000F")
    assert fmt == "codebreaker" and [o.kind for o in ops] == ["write16", "write16"]
    assert ops[0].addr == 0x020257BC and ops[0].value == 0x423F


def test_codebreaker_slide():
    ops = cheats.parse_codebreaker("4203BB22 0384\n00000003 0004")
    assert [(o.addr, o.value) for o in ops] == [(0x0203BB22, 900), (0x0203BB26, 900), (0x0203BB2A, 900)]


def test_codebreaker_refuses_rom_addresses():
    with pytest.raises(ValueError):
        cheats.parse_codebreaker("88000000 0001")


def test_action_replay_v3_rom_patch():
    # 00000000 18016B17 / 00002101 00000000 encrypted with the AR v3 key: ROM 0x0802D62E = 0x2101
    ops, fmt = cheats.parse_encrypted("87ACF659 707466DC\n8BB602F7 8CEB681A")
    assert fmt == "par3" and ops[0].kind == "rompatch" and ops[0].addr == 0x0802D62E and ops[0].data == "0121"


def test_mgba_cheats_file():
    blocks = cheats.parse_mgba_cheats("# Geld\n820257BC 423F\n# Leer\n!disabled\n")
    assert blocks == [{"name": "Geld", "code": "820257BC 423F", "fmt": "auto"}]


def test_builtin_fail_closed_on_foreign_rom():
    rom = bytes(0x100000)
    found = {c.id: c for c in cheats.builtin(rom)}
    assert all(c.fehler for c in found.values())


def test_builtin_finds_pattern_once():
    rom = bytearray(0x100000)
    rom[0x5000:0x500A] = bytes.fromhex("0448814203D0C0200001")
    c = {c.id: c for c in cheats.builtin(bytes(rom))}["dev.durch_waende"]
    assert not c.fehler and c.ops[0].addr == 0x08005006 and c.ops[0].expect == "c020"
    rom[0x9000:0x900A] = bytes.fromhex("0448814203D0C0200001")  # twice: refuse
    c = {c.id: c for c in cheats.builtin(bytes(rom))}["dev.durch_waende"]
    assert c.fehler


class FakeEmu:
    def __init__(self):
        self.ram = bytearray(0x40000)

    def read(self, addr, n):
        o = addr - 0x02000000
        return bytes(self.ram[o:o + n])

    def write(self, addr, data):
        o = addr - 0x02000000
        self.ram[o:o + len(data)] = data


def test_apply_ops_conditions():
    emu = FakeEmu()
    ops = cheats.parse_codebreaker("72000010 0005\n32000020 0063")
    cheats.apply_ops(emu, ops)
    assert emu.ram[0x20] == 0          # condition false: next code skipped
    emu.ram[0x10:0x12] = struct.pack("<H", 5)
    cheats.apply_ops(emu, ops)
    assert emu.ram[0x20] == 0x63


def test_template_cheat_needs_values(tmp_path):
    book = cheats.CheatBook(tmp_path / "cheats.json")
    c = book.add("Wildes Pokémon", "8202404C XXXX", fmt="codebreaker")
    assert c.variablen == ["XXXX"] and c.ops == []

    class Emu:
        frame_hooks: dict = {}

        def patch_rom(self, *a, **k):
            pass

    r = cheats.Runner(Emu())
    with pytest.raises(ValueError):
        r.enable(c)
    r.enable(c, {"XXXX": "0019"})
    assert r.on[c.id].ops[0].value == 0x19 and c.ops == []


def test_remove_keeps_cheat_restorable(tmp_path):
    book = cheats.CheatBook(tmp_path / "cheats.json")
    c = book.add("Geld", "820257BC 423F")
    book.remove(c.id)
    again = cheats.CheatBook(tmp_path / "cheats.json")
    assert c.id not in again.cheats and again.removed[0]["id"] == c.id
    again.restore(c.id)
    assert c.id in cheats.CheatBook(tmp_path / "cheats.json").cheats


def test_placeholder_inside_word():
    assert cheats.placeholders("320386DC 00XX") == ["XX"]


def test_cheatbook_roundtrip_and_import(tmp_path):
    book = cheats.CheatBook(tmp_path / "cheats.json")
    c = book.add("Geld", "820257BC 423F", sicherheit="vorsicht")
    again = cheats.CheatBook(tmp_path / "cheats.json")
    assert again.cheats[c.id].ops[0].addr == 0x020257BC and again.cheats[c.id].sicherheit == "vorsicht"
    res = book.import_text("<b>Unendlich Geld</b>\n820257BC 423F\n\nKaputt\n820257BC ZZZZ", "test")
    assert res["added"] == ["Unendlich Geld"]
    data = json.loads((tmp_path / "cheats.json").read_text(encoding="utf-8"))
    assert data["format"] == "glyphwerk-cheats/1"


# ---------------------------------------------------------------- saves
def _sector(sid, counter, body=b"", sig=saves.SIG):
    s = bytearray(0x1000)
    s[:len(body)] = body
    size = 0xFF0 if sig == saves.SIG_CFRU else saves.SECTION_SIZE.get(sid, 0xF80)
    total = sum(struct.unpack_from(f"<{size // 4}I", s, 0)) & 0xFFFFFFFF
    chk = ((total >> 16) + total) & 0xFFFF
    struct.pack_into("<HHII", s, 0xFF4, sid, chk, sig, counter)
    return bytes(s)


def test_read_save_knows_the_cfru_signature():
    name = encode("NEVIO")[0] + b"\xff"
    s0 = bytearray(0xFF0)
    s0[0:len(name)] = name
    s0[0xFE0] = 7  # CFRU uses the end of the sector too, so the sum runs to 0xFF0
    data = b"".join(_sector(i, 1, bytes(s0) if i == 0 else b"\x01" * 0xFF0, saves.SIG_CFRU) for i in range(14))
    info = saves.read_save(data + bytes(0x12000))
    assert info["gen3"] and info["engine"] == "cfru" and info["player"] == "NEVIO"
    assert info["checksums_ok"] == 14


def test_read_save_picks_newer_slot_and_player():
    name = encode("GLYPH")[0] + b"\xff"
    s0 = bytearray(0xF24)
    s0[0:len(name)] = name
    struct.pack_into("<HBB", s0, 0xE, 12, 34, 56)
    struct.pack_into("<I", s0, 0xAC, 1)
    slot_a = b"".join(_sector(i, 5, bytes(s0) if i == 0 else b"") for i in range(14))
    s0b = bytearray(s0)
    struct.pack_into("<HBB", s0b, 0xE, 13, 0, 0)
    slot_b = b"".join(_sector(i, 6, bytes(s0b) if i == 0 else b"") for i in range(14))
    info = saves.read_save(slot_a + slot_b + bytes(0x4000))
    assert info["gen3"] and info["slot"] == 1 and info["player"] == "GLYPH" and info["play_time"] == "13:00:00"
    assert info["checksums_ok"] == 14 and info["family"] == "FRLG"


def test_scan_marks_junk(tmp_path):
    (tmp_path / "junk.sav").write_bytes(bytes(0x20000))
    rows = saves.scan(tmp_path)
    assert rows[0]["fits"] == "nein"


# ---------------------------------------------------------------- tables
def _rom_with_items(n=60):
    rom = bytearray(0x200000)
    table = 0x100000
    struct.pack_into("<I", rom, 0x1C8, 0x08000000 + table)
    for i in range(n):
        e = table + i * 44
        nm = encode(f"Item{i}")[0] + b"\xff" if i else b"\xff"
        rom[e:e + len(nm)] = nm
        struct.pack_into("<HH", rom, e + 14, i, i * 10)
    return rom


def test_find_items_and_edit():
    rom = _rom_with_items()
    t = tables.find_items(bytes(rom))
    assert t["ok"] and t["stride"] == 44 and t["count"] == 60
    off, data = tables.item_edit_bytes(bytes(rom), t, 5, "price", 1234)
    assert off == 0x100000 + 5 * 44 + 16 and data == struct.pack("<H", 1234)
    with pytest.raises(ValueError):
        tables.item_edit_bytes(bytes(rom), t, 5, "name", "Viel zu langer Name")


def test_shop_cannot_grow():
    shop = {"list": 0x1000, "items": [1, 2]}
    off, data = tables.shop_edit_bytes(shop, [2])
    assert data == struct.pack("<HHH", 2, 0, 0)
    with pytest.raises(ValueError):
        tables.shop_edit_bytes(shop, [1, 2, 3])


def test_string_end_rejects_fragments():
    rom = bytearray(64)
    txt = encode("Hallo Welt")[0] + b"\xff"
    rom[8:8 + len(txt)] = txt
    rom[7] = 0xFF
    assert string_end(bytes(rom), 8) == 8 + len(txt) - 1
    assert string_end(bytes(rom), 14) == -1  # starts after a space inside a text


# ---------------------------------------------------------------- profiles
def test_profiles_live_in_home(tmp_path, monkeypatch):
    monkeypatch.setenv("GLYPHWERK_HOME", str(tmp_path))
    ident = {"crc32": "deadbeef", "code": "BPRE", "title": "POKEMON FIRE", "file": "x.gba"}
    p = hackprofile.create("Pokémon Testhack", ident, sprache="de")
    assert p.id == "pokemon-testhack" and (tmp_path / "desk/hacks/pokemon-testhack/profil.json").exists()
    found, lang = hackprofile.find_for(ident)
    assert found.id == p.id and lang["sprache"] == "de"


def _synthetic_world() -> bytes:
    rom = bytearray(0x10000)
    P = 0x08000000

    def w32(o, v):
        struct.pack_into("<I", rom, o, v)

    w32(0x1000, 10)
    w32(0x1004, 8)
    for k in range(4):
        w32(0x1008 + 4 * k, P + 0x2000)
    rom[0x1100:0x1104] = bytes([1, 0, 0, 1])
    w32(0x1104, P + 0x1200)
    w32(0x1110, P + 0x1300)
    rom[0x1200] = 1
    struct.pack_into("<hh", rom, 0x1204, 3, 4)
    w32(0x1210, P + 0x3000)
    struct.pack_into("<hh", rom, 0x1300, 5, 6)
    rom[0x1305] = 7
    w32(0x1308, 13 | (0x20 << 16) | (1 << 24))
    for g in range(3):
        h = 0x1400 + 0x40 * g
        w32(h, P + 0x1000)
        w32(h + 4, P + 0x1100)
        rom[h + 20] = 0x58
        w32(0x1600 + 0x10 * g, P + h)
        w32(0x1700 + 4 * g, P + 0x1600 + 0x10 * g)
    for k in range(20):
        w32(0x1800 + 4 * k, P + 0x1900 + 8 * k)
        rom[0x1900 + 8 * k:0x1900 + 8 * k + 4] = bytes([0xBB, 0xBC, 0xBD, 0xFF])
    rom[0x3000:0x300C] = bytes.fromhex("1a00800d001a018001000901")
    return bytes(rom)


def test_maps_events_and_item_sources():
    rom = _synthetic_world()
    res = maps.read_maps(rom)
    assert res["ok"] and res["offset"] == 0x1700 and len(res["maps"]) == 3
    m = res["maps"][0]
    assert (m.width, m.height, m.name) == (10, 8, "ABC")
    assert m.objects[0]["x"] == 3 and m.objects[0]["script"] == 0x3000
    assert m.signs[0]["item"] == 13 and m.signs[0]["menge"] == 1
    src = maps.item_sources(rom, res["maps"])
    arts = sorted(s["art"] for s in src[13])
    assert arts.count("versteckt") == 3 and "Fund" in arts
    fund = next(s for s in src[13] if s["art"] == "Fund")
    assert fund["sicher"] and fund["wo"].startswith("Figur 1")
