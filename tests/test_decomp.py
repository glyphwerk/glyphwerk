"""Decomp projects (pokeemerald, pokefirered, pokeemerald-expansion) and the CFRU engine profile.

All inputs are the small synthetic projects under tests/data/decomp and bytes built in the tests; no ROM, no save
and no game text. ``make`` is never run: the build test uses a fake process.
"""

import http.client
import json
import struct
import threading
from pathlib import Path

import pytest

from glyphwerk.decomp import DecompProject, NotADecomp, build, cparse, detect, font
from glyphwerk.decomp.trainers import parse_party
from glyphwerk.engines import cfru
from glyphwerk.engines import detect as engine_detect

DATA = Path(__file__).parent / "data" / "decomp"


@pytest.fixture(scope="module")
def emerald():
    return DecompProject(DATA / "mini_emerald")


# ---------------------------------------------------------------- detection
def test_detect_kinds(tmp_path):
    assert detect(DATA / "mini_emerald")[0] == "pokeemerald"
    assert detect(DATA / "mini_firered")[0] == "pokefirered"
    assert detect(DATA / "mini_expansion")[0] == "pokeemerald-expansion"
    with pytest.raises(NotADecomp):
        detect(tmp_path)


def test_detect_firered_config_mk(tmp_path):
    # pokefirered keeps the game code in config.mk without the language letter
    (tmp_path / "Makefile").write_text("include config.mk\n", encoding="utf-8")
    (tmp_path / "config.mk").write_text("ifeq ($(GAME_VERSION),FIRERED)\n  GAME_CODE   := BPR\n  BUILD_NAME  := firered\n"
                                        "endif\n", encoding="utf-8")
    kind, ev = detect(tmp_path)
    assert kind == "pokefirered" and "GAME_CODE BPR (config.mk)" in ev


# ---------------------------------------------------------------- C reader
def test_cparse_keeps_strings_and_splits_top_level():
    src = 'a = "x // not a comment", /* gone */ b = {1, 2} // gone too\n'
    clean = cparse.strip_comments(src)
    assert '"x // not a comment"' in clean and "gone" not in clean
    assert cparse.split_top(".a = {1, 2}, .b = _(\"x, y\"), .c = 3") == [".a = {1, 2}", '.b = _("x, y")', ".c = 3"]
    assert cparse.string_value('COMPOUND_STRING("a\\n" "b")') == "a\\nb"
    assert cparse.string_value('_("say \\"hi\\"")') == 'say "hi"'
    assert cparse.string_value("ITEM_NAME(x)") is None
    assert cparse.value("0x40") == 64 and cparse.value("(A >= B) ? 1 : 2") == "(A >= B) ? 1 : 2"


def test_preprocessor_branches_keep_braces_balanced():
    # the shape pokeemerald-expansion uses inside its item table
    src = ('const struct ItemInfo gItemsInfo[] =\n{\n    [ITEM_A] =\n    {\n        .description = COMPOUND_STRING(\n'
           '            "works\\n"\n        #if B_GEN >= GEN_4\n            "in water."),\n        #else\n'
           '            "on the floor."),\n        #endif\n        .price = 10,\n    },\n'
           '#if 0\n    [ITEM_OLD] = { .price = 1, },\n#else\n    [ITEM_NEW] = { .price = 2, },\n#endif\n};\n')
    clean = cparse.clean(src)
    assert clean.count("\n") == src.count("\n")            # line numbers stay
    body = cparse.array_blocks(clean, "gItemsInfo")["gItemsInfo"]
    entries = {e.key: e for e in cparse.designated(clean, body[0], body[1])}
    assert set(entries) == {"ITEM_A", "ITEM_NEW"}
    assert cparse.string_value(entries["ITEM_A"].raw("description")) == "works\\nin water."


# ---------------------------------------------------------------- items
def test_items_from_c_with_named_descriptions(emerald):
    d = emerald.items()
    assert d["quelle"] == "src/data/items.h" and d["tabelle"] == "gItems"
    by = {r["id"]: r for r in d["rows"]}
    assert by["ITEM_TEST_TONIC"]["name"] == "TEST TONIC" and by["ITEM_TEST_TONIC"]["price"] == 300
    assert by["ITEM_TEST_TONIC"]["description"] == "Restores a little\\nenergy of one\\ntest creature."
    assert by["ITEM_ROUND_STONE"]["price"] == 0x40
    assert by["ITEM_ROUND_STONE"]["description"] == 'A stone that is\\nperfectly "round".'
    assert by["ITEM_ROUND_STONE"]["pocket"] == "POCKET_KEY_ITEMS"
    assert by["ITEM_TEST_TONIC"]["zeile"] > 0


def test_items_from_json_and_expansion_macros():
    fr = DecompProject(DATA / "mini_firered").items()
    lamp = fr["rows"][1]
    assert (lamp["id"], lamp["name"], lamp["price"]) == ("ITEM_CAVE_LAMP", "CAVE LAMP", 450)
    assert lamp["description"] == "A small lamp that\\nlights up dark caves."
    ex = DecompProject(DATA / "mini_expansion").items()
    berry = ex["rows"][1]
    assert berry["name"] == "Glow Berry" and berry["description"] == "A berry that shines\\nsoftly at night."
    assert berry["price"] is None and berry["price_ausdruck"] == "(I_PRICE >= GEN_7) ? 80 : 20"


# ---------------------------------------------------------------- trainers
def test_trainers_from_c_both_party_styles(emerald):
    rows = {t["id"]: t for t in emerald.trainers()["rows"]}
    mira = rows["TRAINER_MIRA_1"]
    assert mira["name"] == "MIRA" and mira["items"] == ["ITEM_TEST_TONIC"] and not mira["doppel"]
    assert [(m["species"], m["level"]) for m in mira["mons"]] == [("SPECIES_PEBBLET", 12)]
    twins = rows["TRAINER_JON_AND_LIV"]
    assert twins["doppel"] and twins["party"] == "sParty_JonAndLiv"
    assert twins["mons"][0]["moves"] == ["MOVE_TACKLE", "MOVE_SPARK"] and twins["mons"][0]["item"] == "ITEM_TEST_TONIC"
    assert twins["mons"][1]["item"] is None


def test_trainers_party_format():
    rows = {t["id"]: t for t in DecompProject(DATA / "mini_expansion").trainers()["rows"]}
    rosa = rows["TRAINER_ROSA"]
    assert rosa["name"] == "Rosa" and rosa["doppel"] and rosa["items"] == ["Glow Berry", "Glow Berry"]
    first, second = rosa["mons"]
    assert (first["nickname"], first["species"], first["gender"], first["item"], first["level"]) == \
        ("Sprouty", "Leafkin", "F", "Glow Berry", 18)
    assert first["moves"] == ["Vine Whip", "Growth"] and first["attrs"]["Nature"] == "Bold"
    assert (second["species"], second["level"], second["moves"]) == ("Pebblet", 17, ["Rollout"])
    assert rows["TRAINER_NONE"]["mons"] == []


def test_party_species_with_gender_only():
    t = parse_party("=== TRAINER_X ===\nName: X\n\nPebblet (M) @ Oran Berry\nLevel: 5\n")[0]
    m = t["mons"][0]
    assert (m["species"], m["nickname"], m["gender"], m["item"], m["level"]) == ("Pebblet", None, "M", "Oran Berry", 5)


# ---------------------------------------------------------------- maps
def test_maps_in_group_order_with_sizes_and_errors(emerald):
    d = emerald.maps()
    assert [m["folder"] for m in d["maps"]] == ["TestTown", "TestRoute"]
    town = d["maps"][0]
    assert (town["group"], town["num"], town["width"], town["height"]) == (0, 0, 20, 20)
    assert (town["objects"], town["warps"], town["coords"], town["bgs"]) == (2, 1, 1, 2)
    assert d["fehler"] == ["data/maps/TestTown_House/map.json nicht lesbar"]
    with pytest.raises(FileNotFoundError):
        emerald.map("../mini_firered")


# ---------------------------------------------------------------- texts and speakers
def test_texts_with_users_and_speakers(emerald):
    by = {t["label"]: t for t in emerald.texts()["texts"]}
    welcome = by["TestTown_Text_WelcomeTraveler"]
    assert welcome["text"] == "Welcome, traveler!\\nOur town is small, but warm.$"
    assert welcome["map"] == "TestTown" and welcome["genutzt_von"] == ["TestTown_EventScript_OldWoman"]
    assert [(s["art"], s["gfx"]) for s in welcome["sprecher"]] == [("Figur", "OBJ_EVENT_GFX_OLD_WOMAN")]
    # reached through goto_if_set: the old woman still says it
    assert by["TestTown_Text_SafeTrip"]["sprecher"][0]["gfx"] == "OBJ_EVENT_GFX_OLD_WOMAN"
    assert by["TestTown_Text_TownSign"]["sprecher"][0]["art"] == "Schild"
    assert by["TestTown_Text_WaitPlease"]["sprecher"][0]["art"] == "Auslöser"
    assert by["TestRoute_Text_MiraDefeat"]["sprecher"][0]["gfx"] == "OBJ_EVENT_GFX_HIKER"
    assert by["gText_TestYesNo"]["text"] == "YES$" and by["gText_TestYesNo#2"]["text"] == "NO$"
    assert by["gText_TestQuit"]["art"] == "c" and "sText_NotAString" not in by
    assert by["TestTown_Text_BoyRunsFast"]["zu_breit"] and not welcome["zu_breit"]
    assert by["TestTown_Text_WaitPlease"]["px"] is not None   # {STR_VAR_1} is measured as a buffer


def test_poryscript_texts():
    by = {t["label"]: t for t in DecompProject(DATA / "mini_firered").texts()["texts"]}
    assert by["TestCave_Text_LampWorks"]["text"] == "Your lamp makes all\\nthe difference!$"
    inline = by["TestCave_EventScript_Scientist:inline1"]
    assert inline["text"] == "It's too dark to read\\nmy notes in here.$"
    assert inline["sprecher"][0]["gfx"] == "OBJ_EVENT_GFX_SCIENTIST"
    assert by["TestCave_Text_LampWorks"]["sprecher"][0]["gfx"] == "OBJ_EVENT_GFX_SCIENTIST"


def test_export_and_summary(emerald):
    rows = {r["id"]: r for r in emerald.export_texts()}
    r = rows["TestRoute_Text_MiraIntro"]
    assert r["quelle"].startswith("data/maps/TestRoute/scripts.inc:") and r["karte"] == "TestRoute"
    assert r["sprecher"] == [{"map": "TestRoute", "art": "Figur", "nr": 1, "gfx": "OBJ_EVENT_GFX_HIKER"}]
    s = emerald.summary()
    assert s["art"] == "pokeemerald" and s["texte"]["anzahl"] == len(rows)
    assert (s["texte"]["zu_breit"], s["texte"]["knapp"], s["texte"]["nicht_messbar"]) == (1, 1, 0)


# ---------------------------------------------------------------- widths with the project's own charmap and font
def test_width_uses_project_charmap_and_font(emerald):
    tx = emerald.texts()
    assert tx["messung"] == {"zeichen": "charmap.txt", "breiten": "src/fonts.c (gFontNormalLatinGlyphWidths)",
                             "fenster_px": 216}
    by = {t["label"]: t for t in tx["texts"]}
    # synthetic font: 5 px per glyph, 3 px per space; "Our town is small, but warm." = 23 glyphs + 5 spaces
    assert by["TestTown_Text_WelcomeTraveler"]["px"] == 23 * 5 + 5 * 3
    bring = by["gText_TestBring"]            # fits with short buffers, overflows with the longest ones
    assert (bring["px_ohne_puffer"], bring["px"], bring["zu_breit"], bring["knapp"]) == (105, 225, False, True)
    color = by["gText_TestColor"]            # control codes and their arguments take no room on the line
    assert (color["px"], color["unbekannt"]) == (4 * 5 + 3 + 8 * 5, [])


def test_width_unknown_character_is_not_measured():
    pf = font.ProjectFont(DATA / "mini_emerald", "pokeemerald")
    raw, bad = pf.encode("Hi {PLAYER}!\\n{COLOR RED}OK")
    assert raw == bytes([0xC2, 0xDD, 0x00, 0xFD, 0x01, 0xAB, 0xFE, 0xFC, 0x01, 0x00, 0xC9, 0xC5])
    assert bad == []
    res = pf.width("Price: 5~ {MYSTERY}$")
    assert res["px"] is None and res["unbekannt"] == ["{MYSTERY}", "~"]


def test_width_falls_back_to_firered_codec():
    tx = DecompProject(DATA / "mini_firered").texts()
    assert tx["messung"]["breiten"] == "Glyphwerk (FireRed-Schrift)" and tx["messung"]["fenster_px"] == 208
    assert all(t["px"] is not None for t in tx["texts"])


# ---------------------------------------------------------------- build on request
def test_build_command_is_checked():
    assert build.command("make") == ["make"]
    assert build.command("make", "modern", 8) == ["make", "modern", "-j8"]
    for bad in ("-f evil", "a;b", "x" * 41, "--eval=x"):
        with pytest.raises(ValueError):
            build.command("make", bad)
    with pytest.raises(ValueError):
        build.command("make", "", 100)


class FakeProc:
    def __init__(self, cmd, cwd, **kw):
        self.cmd, self.cwd = cmd, cwd
        (Path(cwd) / "game.gba").write_bytes(b"\0" * 16)
        self.stdout = iter(["gcc src/a.c\n", "done\n"])

    def wait(self):
        return 0

    def terminate(self):
        pass


def test_build_runs_only_on_request(tmp_path, monkeypatch):
    proj = tmp_path / "p"
    (proj / "data/maps").mkdir(parents=True)
    (proj / "data/maps/map_groups.json").write_text('{"group_order": []}', encoding="utf-8")
    (proj / "Makefile").write_text("GAME_CODE := BPEE\n", encoding="utf-8")
    fake_make = tmp_path / "make.exe"
    fake_make.write_bytes(b"")
    monkeypatch.setenv("GLYPHWERK_MAKE", str(fake_make))
    p = DecompProject(proj)
    assert p.build_status() is None                      # opening a project builds nothing
    st = p.start_build("", 2, popen=FakeProc)
    assert st["befehl"] == f"{fake_make} -j2"
    for _ in range(100):
        if not p.job.running:
            break
        threading.Event().wait(0.01)
    s = p.build_status()
    assert s["rueckgabe"] == 0 and s["log"] == ["gcc src/a.c", "done"]
    assert [Path(r).name for r in s["roms"]] == ["game.gba"]
    monkeypatch.setenv("GLYPHWERK_MAKE", str(tmp_path / "missing.exe"))
    with pytest.raises(ValueError, match="make nicht gefunden"):
        p.start_build()


# ---------------------------------------------------------------- CFRU engine profile
def _rom(moved=True, hook=True, code=b"BPRE"):
    rom = bytearray(0x1000)
    rom[0xAC:0xB0] = code
    target = 0x900 if moved else 0x300
    struct.pack_into("<I", rom, 0x1C0, 0x08000000 + target)   # ability names via the header
    struct.pack_into("<I", rom, 0x150, cfru.SAVEBLOCK1_FLAGS)
    if hook:
        rom[0xA00:0xA00 + len(cfru.HOOK_PATTERN)] = cfru.HOOK_PATTERN
    return bytes(rom)


def test_cfru_detect_and_tables(monkeypatch):
    monkeypatch.setattr(cfru, "VANILLA_END", 0x800)
    res = engine_detect(_rom())
    assert res["engine"] == "cfru" and res["score"] == 6
    assert cfru.tables(_rom())["ability_names"] == {"offset": 0x900, "moved": True, "agree": True,
                                                    "places": [{"kind": "header", "at": 0x1C0, "points_to": 0x900}]}
    assert cfru.header(_rom())["values"]["flags_offset"] == 0xEE0
    assert engine_detect(_rom(moved=False, hook=False))["engine"] is None      # plain FireRed is no CFRU hack
    assert engine_detect(_rom(code=b"BPEE"))["engine"] is None


def _save(signature, sizes):
    data = bytearray(b"\xff" * 0x20000)
    for sid in range(14):
        o = sid * cfru.SECTOR
        body = bytes((sid * 7 + i) & 0xFF for i in range(0xFF0))
        data[o:o + 0xFF0] = body
        total = sum(struct.unpack_from(f"<{sizes[sid] // 4}I", body)) & 0xFFFFFFFF
        chk = ((total >> 16) + total) & 0xFFFF
        struct.pack_into("<HHII", data, o + cfru.FOOTER, sid, chk, signature, 5)
    return bytes(data)


def test_cfru_save_layout():
    s = cfru.save_engine(_save(0x01121999, cfru.CFRU_SECTION_SIZES))
    assert (s["engine"], s["checksums_ok"], s["signature"]) == ("cfru", 14, "0x01121999")
    v = cfru.save_engine(_save(cfru.VANILLA_SIGNATURE, cfru.FRLG_SECTION_SIZES))
    assert (v["engine"], v["checksums_ok"]) == ("frlg", 14)
    c = cfru.save_engine(_save(cfru.VANILLA_SIGNATURE, cfru.CFRU_SECTION_SIZES))   # CFRU with the default signature
    assert (c["engine"], c["checksums_ok"]) == ("cfru", 14)
    assert cfru.save_engine(b"\xff" * 0x20000)["engine"] is None
    assert cfru.flag_info(0x911)["name"] == "FLAG_NO_RANDOM_WILD_ENCOUNTERS" and cfru.flag_info(0x5) is None


# ---------------------------------------------------------------- studio API
def test_studio_decomp_api(tmp_path, monkeypatch):
    monkeypatch.setenv("GLYPHWERK_HOME", str(tmp_path / "home"))
    from glyphwerk.desk import app
    studio = app.Studio()
    handler = type("H", (app.Handler,), {"studio": studio, "sitzung": "tok"})
    httpd = app.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    port = httpd.server_address[1]

    def call(method, path, body=None):
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        data = json.dumps(body).encode() if body is not None else None
        c.request(method, "/api/" + path, body=data, headers={"X-Glyphwerk-Token": "tok", "Host": f"127.0.0.1:{port}"})
        r = c.getresponse()
        return r.status, json.loads(r.read() or b"null")

    try:
        assert call("GET", "decomp/items")[0] == 409
        code, s = call("POST", "decomp/open", {"folder": str(DATA / "mini_emerald")})
        assert code == 200 and s["art"] == "pokeemerald" and s["karten"]["anzahl"] == 2
        code, t = call("GET", "decomp/texts?q=gravel")
        assert code == 200 and t["hits"] == 1 and t["rows"][0]["label"] == "TestRoute_Text_MiraDefeat"
        code, m = call("GET", "decomp/maps/TestTown")
        assert code == 200 and len(m["texte"]) == 5
        assert call("GET", "decomp/maps/..%2Fx")[0] == 404
        assert call("POST", "decomp/build", {})[0] == 428              # no build without the confirmation
        assert call("GET", "decomp/build")[1]["laeuft"] is False
        assert call("POST", "decomp/open", {"folder": str(tmp_path)})[0] == 400
    finally:
        httpd.shutdown()
