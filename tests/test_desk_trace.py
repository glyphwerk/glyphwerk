"""Live trace of the desk studio: script contexts, map header copy, attribution, flags. Synthetic memory only."""
import struct

from test_desk import _synthetic_world  # tests/ is on sys.path under pytest (rootdir-relative import mode)

from glyphwerk.desk import maps, trace

P = 0x08000000


class FakeEmu:
    """Just enough of the emulator for the trace: two RAM blocks with read/write and block()."""

    def __init__(self):
        self.iwram = bytearray(0x8000)
        self.ewram = bytearray(0x40000)

    def _buf(self, addr):
        if 0x03000000 <= addr < 0x03008000:
            return self.iwram, addr - 0x03000000
        return self.ewram, addr - 0x02000000

    def read(self, addr, n):
        b, o = self._buf(addr)
        return bytes(b[o:o + n])

    def write(self, addr, data):
        b, o = self._buf(addr)
        b[o:o + len(data)] = data


def _world_with_text():
    rom = bytearray(_synthetic_world())
    # the object script at 0x3000 goes on with: loadword 0, text at 0x5000
    rom[0x300C:0x3012] = bytes([0x0F, 0x00]) + struct.pack("<I", P + 0x5000)
    rom[0x5000:0x5004] = bytes([0xBB, 0xBC, 0xBD, 0xFF])
    return bytes(rom)


def _ctx(buf, off, mode, sp, data0=0):
    buf[off] = 0
    buf[off + 1] = mode
    struct.pack_into("<I", buf, off + 8, sp)
    struct.pack_into("<II", buf, off + 0x5C, P + 0x8000, P + 0x8000 + 0x354)
    struct.pack_into("<I", buf, off + 0x64, data0)


def _setup():
    rom = _world_with_text()
    res = maps.read_maps(rom)
    m = res["maps"][0]
    emu = FakeEmu()
    _ctx(emu.iwram, 0xEB0, 0, 0)
    _ctx(emu.iwram, 0xF28, 0, 0)
    # the game's copy of the current map header, and SaveBlock1 at EWRAM 0x1000 with the player at (3,5)
    emu.ewram[0x36DFC:0x36DFC + 12] = struct.pack("<III", P + m.layout, P + m.events, 0)
    struct.pack_into("<I", emu.iwram, 0x5008, 0x02001000)
    struct.pack_into("<hh", emu.ewram, 0x1000, 3, 5)
    tr = trace.Trace(rom, res["maps"], maps.Places(res["maps"]), {0x5000},
                     lambda a: "ABC" if a == 0x5000 else "?", res["names"])
    return rom, res, emu, tr


def test_finds_script_contexts_and_map_by_shape():
    rom, res, emu, tr = _setup()
    assert trace.find_script_contexts(bytes(emu.iwram), bytes(emu.ewram), len(rom)) == [0x03000EB0, 0x03000F28]
    assert trace.find_map_header_copy(bytes(emu.ewram), tr.keys) == 0x02036DFC


def test_hook_records_map_script_text_and_flags():
    rom, res, emu, tr = _setup()
    tr.ctx = [0x03000EB0, 0x03000F28]
    tr.header_addr = 0x02036DFC
    for _ in range(15):
        tr.hook(emu)
    assert tr.history[0]["art"] == "karte" and tr.history[0]["karte"].startswith("ABC")
    # talking to object 1: the script runs and loads its message
    _ctx(emu.iwram, 0xEB0, 1, P + 0x3012, P + 0x5000)
    tr.hook(emu)
    kinds = [e["art"] for e in tr.history]
    assert kinds[:2] == ["text", "skript"]
    text = tr.history[0]
    assert text["text"] == "ABC" and text["ort"]["wo"].startswith("Figur 1") and text["ort"]["sicher"]
    # the script sets a story flag: reported with the event; a counter that changes on its own is muted
    trace.set_flag(emu, 0x500, True)
    for _ in range(15):
        tr.hook(emu)
    flag = next(e for e in tr.history if e["art"] == "flag")
    assert flag["adr"] == "0x0500" and flag["an"] and flag["ort"]["wo"].startswith("Figur 1")
    _ctx(emu.iwram, 0xEB0, 0, 0)
    for _ in range(60):
        tr.hook(emu)
    struct.pack_into("<H", emu.ewram, 0x1000 + trace.VARS_OFF + 2 * 0x21, 7)
    for _ in range(15):
        tr.hook(emu)
    assert not any(e["art"] == "var" for e in tr.history) and ("v", 0x4021) in tr._noisy


def test_group_tables_outside_the_master_table():
    rom = bytearray(_synthetic_world())
    for k in range(2):  # two more headers, listed only in a table that the master table does not name
        h = 0x1500 + 0x40 * k
        struct.pack_into("<II", rom, h, P + 0x1000, P + 0x1100)
        rom[h + 20] = 0x58
        struct.pack_into("<I", rom, 0x1A00 + 4 * k, P + h)
    res = maps.read_maps(bytes(rom))
    extra = [m for m in res["maps"] if m.extra]
    assert len(res["maps"]) == 5 and [(m.group, m.num) for m in extra] == [(100, 0), (100, 1)]
    assert extra[0].short()["extra"] and extra[0].name == "ABC"


def test_sprite_tables_trainers_and_pokemon():
    from glyphwerk.desk import content
    from glyphwerk.gfx.lz77 import compress_lz77
    rom = bytearray(0x40000)
    pic = compress_lz77(bytes(range(256)) * 8)                       # 0x800 bytes of tiles
    pal = compress_lz77(struct.pack("<16H", *[0x001F * (i & 1) for i in range(16)]))
    rom[0x30000:0x30000 + len(pic)] = pic
    rom[0x32000:0x32000 + len(pal)] = pal

    def table(at, n, size_field):
        for i in range(n):
            e = at + 8 * i
            if size_field:
                struct.pack_into("<IHH", rom, e, P + 0x30000, 0x800, i)
            else:
                struct.pack_into("<IHH", rom, e, P + 0x32000, i if i < 12 else 3, 0)  # placeholder tags later

    table(0x1000, 12, True)     # trainer pictures
    table(0x1100, 12, False)    # trainer palettes
    table(0x2000, 30, True)     # Pokemon pictures
    table(0x2200, 30, False)    # Pokemon palettes
    runs = content.sprite_tables(bytes(rom))
    t = content.pick_tables(runs, 10)
    m = content.pick_tables(runs, 0, longest=True)
    assert (t["pics"], t["pals"], t["count"]) == (0x1000, 0x1100, 12)
    assert (m["pics"], m["pals"], m["count"]) == (0x2000, 0x2200, 30)
    w, h, rgba = content.pic_png(bytes(rom), t, 3)
    assert (w, h) == (64, 64) and len(rgba) == 64 * 64 * 4


def test_text_editing_without_control_codes():
    from glyphwerk.desk import textedit
    game = "Brechen wir mit unseren neuen\\nPokémon hier aus!\\pLos!"
    plain = textedit.to_plain(game)
    assert plain == "Brechen wir mit unseren neuen Pokémon hier aus!\n\nLos!"
    long = textedit.layout("Wir brechen jetzt mit unseren neuen Pokémon hier aus, und zwar sofort, bevor die Wachen kommen!")
    assert long.count("\\n") == 1 and long.count("\\l") >= 1 and "\\p" not in long
    assert all(w <= textedit.BOX_PX for w in textedit.check(long)["zeilen"])
    assert textedit.from_plain(plain, game) == game              # unchanged text keeps its own breaks
    assert textedit.layout(plain).count("\\p") == 1
    assert textedit.check("Hallo €")["nicht_darstellbar"] == ["€"]


def test_text_placement_in_place_and_moved():
    from glyphwerk.codec.pcs import encode
    from glyphwerk.desk import textedit
    rom = bytearray(b"\xff" * 0x4000)
    old = encode("Hallo Welt", terminate=True)[0]
    rom[0x100:0x100 + len(old)] = old
    struct.pack_into("<I", rom, 0x200, P + 0x100)               # aligned pointer (table)
    rom[0x301:0x303] = bytes([0x0F, 0x00])                        # loadword 0, <text> inside a script
    struct.pack_into("<I", rom, 0x303, P + 0x100)
    rom[0x2000:0x2010] = bytes(16)                                # not free
    short = encode("Hi", terminate=True)[0]
    parts = textedit.placement(bytes(rom), 0x100, 0x100 + len(old) - 1, short, [])
    assert parts == [{"offset": 0x100, "bytes": short.hex(), "orig": bytes(rom[0x100:0x100 + len(short)]).hex()}]
    longer = encode("Hallo du schöne weite Welt", terminate=True)[0]
    parts = textedit.placement(bytes(rom), 0x100, 0x100 + len(old) - 1, longer, [])
    new_at = parts[0]["offset"]
    assert new_at >= 0x2000 and new_at % 4 == 0 and {p["offset"] for p in parts[1:]} == {0x200, 0x303}
    assert all(p["bytes"] == struct.pack("<I", P + new_at).hex() for p in parts[1:])


def test_cheat_is_all_or_nothing():
    from glyphwerk.desk.cheats import Cheat, Op, Runner

    class PatchEmu:
        def __init__(self):
            self.patches, self.frame_hooks = {}, {}

        def patch_rom(self, name, off, new, expect=None):
            if off > 0x100:
                raise ValueError("ROM sagt etwas anderes")
            self.patches.setdefault(name, []).append(off)

        def unpatch_rom(self, name):
            return len(self.patches.pop(name, []))

    emu = PatchEmu()
    ops = [Op(kind="rompatch", addr=P + 0x10, data="00"), Op(kind="rompatch", addr=P + 0x200, data="00")]
    cheat = Cheat(id="x", name="x", code="", ops=ops)
    run = Runner(emu)
    try:
        run.enable(cheat)
    except ValueError:
        pass
    assert emu.patches == {} and "x" not in run.on


def test_flag_diff_skips_temporary_flags():
    old = bytes(trace.FLAGS_LEN)
    new = bytearray(old)
    new[0] = 0xFF            # temp flags 0x00-0x07: cleared on every map load, not story
    new[0x104] = 0x01        # 0x820 = badge 1
    assert trace.diff_flags(old, bytes(new)) == [(0x820, True)]
    assert trace.BADGE_FLAG == 0x820
