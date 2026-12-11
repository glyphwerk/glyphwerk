"""Werkstatt: inventory, state, context, checks, search and the HTTP API, on two invented mini ROMs."""

import http.client
import json
import struct
import threading

import pytest

from glyphwerk.codec.pcs import encode
from glyphwerk.desk import content, hackprofile, maps, werkstatt

P = 0x08000000
SCRIPT = 0x3000
TABLE = 0x5000

# address -> (translation, source); all wording invented for the tests
TEXTS = {
    0x4000: ("Hallo [#FD01]! Nimm diesen Trank.", "Hello [#FD01]! Take this Potion."),
    0x4100: ("Gleicher Satz hier oben.", "The same sentence here."),
    0x4200: ("Gleicher Satz da unten.", "The same sentence here."),
    0x4300: ("This one is not translated.", "This one is not translated."),
    0x4400: ("Ohne jeden Platzhalter.", "With [#FD02] inside it."),
    0x4500: ("Dies ist eine sehr lange Zeile ohne jeden Umbruch die nie in das Fenster passt.",
             "This is a very long line without a break that never fits."),
    0x4600: ("Nimm jetzt einen Heiltrunk.", "Use a Potion now, please."),
    0x4700: ("Ende gut, alles gut.", "All is well that ends well."),
    0x4800: ("Sehr gut gemacht, [#FD01], das war mutig!", "Well done, [#FD01], that was brave!"),
}
SCRIPT_TEXTS = (0x4000, 0x4500, 0x4704, 0x4800)              # msgbox in the person's script
TABLE_TEXTS = (0x4100, 0x4200, 0x4300, 0x4400, 0x4600, 0x4700, 0x4004)   # 0x4004: a word that points mid-text


def _world() -> bytearray:
    """Three maps that share one event list with one person whose script is at SCRIPT (see test_desk).
    The upper half is free space (0xFF), where a longer text can move."""
    rom = bytearray(0x10000)
    rom[0x8000:] = b"\xff" * 0x8000

    def w32(o, v):
        struct.pack_into("<I", rom, o, v)

    w32(0x1000, 10)
    w32(0x1004, 8)
    for k in range(4):
        w32(0x1008 + 4 * k, P + 0x2000)
    rom[0x1100:0x1104] = bytes([1, 0, 0, 0])
    w32(0x1104, P + 0x1200)
    rom[0x1200] = 1
    struct.pack_into("<hh", rom, 0x1204, 3, 4)
    w32(0x1210, P + SCRIPT)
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
    return rom


def _rom(which: int) -> bytes:
    rom = _world()
    for a, pair in TEXTS.items():
        raw = encode(pair[which])[0] + b"\xff"
        rom[a - 1] = 0xFF
        rom[a:a + len(raw)] = raw
    o = SCRIPT
    for t in SCRIPT_TEXTS:                      # loadword 0, text; callstd 2 (msgbox)
        rom[o:o + 2] = b"\x0f\x00"
        struct.pack_into("<I", rom, o + 2, P + t)
        rom[o + 6:o + 8] = b"\x09\x02"
        o += 8
    rom[o] = 0x02                               # end
    for k, t in enumerate(TABLE_TEXTS):
        struct.pack_into("<I", rom, TABLE + 4 * k, P + t)
    return bytes(rom)


@pytest.fixture
def rows():
    de, en = _rom(0), _rom(1)
    res = maps.read_maps(de)
    assert res["ok"]
    return werkstatt.build_rows(de, content.scan_texts(de), en, maps.Places(res["maps"]))


def by(rows):
    return {r["adr"]: r for r in rows}


def test_scan_finds_unaligned_script_texts():
    de = _rom(0)
    found = {t["adr"] for t in content.scan_texts(de)}
    assert {0x4000, 0x4500, 0x4704} <= found          # only reachable through the msgbox arguments
    slots = content.script_text_slots(de)
    assert slots[0x4500] == [SCRIPT + 8 + 2]


def test_rows_pair_source_map_and_leave_out_fragments(rows):
    b = by(rows)
    assert "0004004" not in b                             # a table word pointing mid-text is not a text
    r = b["0004000"]
    assert r["skript"] and r["karte_id"] and r["wo"].startswith("Figur 1")
    assert r["quelle"] == "Hello [#FD01]! Take this Potion."
    assert not b["0004100"]["skript"] and b["0004100"]["karte_id"] == ""
    de = _rom(0)
    every = werkstatt.build_rows(de, content.scan_texts(de), None, None, bruchstuecke=True)
    assert "0004004" in by(every)


def test_state_confirm_lapses_when_the_text_changes(rows, tmp_path):
    store = werkstatt.Store(tmp_path)
    r = by(rows)["0004100"]
    assert werkstatt.state(r, store) == "offen"
    store.confirm("0004100", r["text"], wer="Mia")
    assert werkstatt.state(r, store) == "bestaetigt"
    changed = {**r, "text": "Anderer Satz hier.", "_nt": None}
    assert werkstatt.state(changed, store) == "veraltet"
    store.confirm("0004200", by(rows)["0004200"]["text"], ki=True)
    assert werkstatt.state(by(rows)["0004200"], store) == "ki"
    edited = werkstatt.with_edits(rows, [{"table": "texts", "index": "0004300", "value": "Dieser ist übersetzt."}])
    assert werkstatt.state(by(edited)["0004300"], store) == "verbessert"
    assert by(rows)["0004300"]["text"] == "This one is not translated."      # the cached rows stay as they were
    stats = werkstatt.statistics(edited, store)["gesamt"]
    assert (stats["bestaetigt"], stats["verbessert"], stats["ki"]) == (1, 1, 1)
    assert stats["geprueft"] == 2 and stats["offen"] == stats["texte"] - 2      # the AI confirmation does not count
    store.reopen("0004100")
    assert werkstatt.state(r, store) == "offen"
    again = werkstatt.Store(tmp_path)                                            # it is all on disk
    assert again.entry("0004200")["ki"] is True and "0004100" not in again.data["texte"]


def test_statistics_per_map(rows, tmp_path):
    store = werkstatt.Store(tmp_path)
    st = werkstatt.statistics(rows, store)
    assert st["quelle_geladen"]
    m = st["karten"][0]
    assert m["texte"] == 4 and m["offen"] == 4                                  # the four msgbox texts
    store.confirm("0004000", by(rows)["0004000"]["text"])
    m = werkstatt.statistics(rows, store)["karten"][0]
    assert (m["geprueft"], m["offen"]) == (1, 3)


def test_context_of_map_is_the_default(rows, tmp_path):
    store = werkstatt.Store(tmp_path)
    karte = by(rows)["0004000"]["karte_id"]
    store.set_context({"stimmung": "fröhlich", "alter": "jung"}, karte=karte)
    store.set_context({"sprecher": "Mia", "alter": "alt"}, adr="0004000", quelle="ki")
    ctx = store.context("0004000", karte)
    assert ctx["felder"] == {"stimmung": "fröhlich", "alter": "alt", "sprecher": "Mia"}
    assert ctx["von_karte"] == ["stimmung"] and ctx["quelle"]["sprecher"] == "ki"
    with pytest.raises(ValueError):
        store.set_context({"farbe": "rot"}, adr="0004000")
    store.set_context({"sprecher": "", "alter": ""}, adr="0004000")
    assert "0004000" not in store.data["texte"]                                 # nothing left, nothing stored


def test_checks_find_each_kind(rows, tmp_path):
    store = werkstatt.Store(tmp_path)
    terms = werkstatt.Terms([("Potion", "Trank", "team")])
    found = werkstatt.checks(rows, store, terms)
    adrs = {k: {f["adr"] for f in v} for k, v in found.items()}
    wide = {f["adr"]: f["knapp"] for f in found["breite"]}
    assert wide == {"0004500": False, "0004800": True}       # 0004800 only overflows with a 7-letter name
    assert adrs["platzhalter"] == {"0004400"}
    assert adrs["unuebersetzt"] == {"0004300"}
    assert adrs["glossar"] == {"0004600"}                                       # 0004000 says "Trank"
    assert any(set(f["adressen"]) == {"0004700", "0004704"} for f in found["geteilt"])
    grp = found["einheitlich"]
    assert len(grp) == 1 and sorted(grp[0]["adressen"]) == ["0004100", "0004200"]
    assert grp[0]["vorschlag"] is None and grp[0]["grund"].startswith("Gleichstand")
    store.ignore("0004600", "glossar:Potion")
    store.ignore("0004400", "platzhalter")
    again = werkstatt.checks(rows, store, terms)
    assert again["glossar"] == [] and again["platzhalter"] == []
    with pytest.raises(ValueError):
        store.ignore("0004400", "farbe")


def test_glossary_rules():
    t = werkstatt.Terms([("Red Orb", "Roter Edelstein", "team")],
                        [("Return", "Rückkehr", "moves"), ("Savage Spin-Out", "", "moves"), ("Spin Out", "Reifendrehung", "moves"),
                         ("Psychic", "Psychokinese", "moves"), ("Potion", "Trank", "items")])
    assert t.missing("Respond to the Red Orb!", "Reagiere auf den Roten Edelstein!") == []    # declined is fine
    assert t.missing("Return to the lab.", "Geh zurück ins Labor.") == []                    # sentence start
    assert [m["begriff"] for m in t.missing("Use Return now.", "Setz jetzt Rückschlag ein.")] == ["Return"]
    assert t.missing("It used Savage Spin Out!", "Es setzte Wirbelnder Hieb ein!") == []     # longer name masks
    assert t.missing("A Psychic type!", "Ein Psycho-Typ!") == []                             # also a type: quiet
    assert [m["begriff"] for m in t.missing("Take this POTION.", "Nimm das.")] == ["Potion"]  # FireRed capitals
    team_wins = werkstatt.Terms([("Potion", "Heiltrunk", "team")], [("Potion", "Trank", "items")])
    assert team_wins.missing("Use a Potion.", "Nimm einen Heiltrunk.") == []


def test_search_filters(rows, tmp_path):
    store = werkstatt.Store(tmp_path)
    found = werkstatt.checks(rows, store, werkstatt.Terms([("Potion", "Trank", "team")]))
    idx = werkstatt.finding_index(found)
    hit = lambda q: [r["adr"] for r in werkstatt.search(rows, store, q, idx)]  # noqa: E731
    assert hit("4300") == ["0004300"]                                           # an address jumps to the text
    assert hit("satz") == ["0004100", "0004200"]
    assert hit("quelle:potion") == ["0004000", "0004600"]
    assert hit('text:"nimm jetzt"') == ["0004600"]
    karte = by(rows)["0004000"]["karte_id"]
    assert hit(f"karte:{karte}") == ["0004000", "0004500", "0004704", "0004800"]
    assert hit("pruefung:unuebersetzt") == ["0004300"]
    store.set_context({"sprecher": "Mia"}, adr="0004500")
    assert hit("sprecher:mia") == ["0004500"]
    store.confirm("0004500", by(rows)["0004500"]["text"])
    assert "0004500" not in hit("status:offen") and hit("status:geprueft") == ["0004500"]
    assert hit("kontext:ja") == ["0004500"]
    with pytest.raises(ValueError):
        hit("farbe:rot")


def test_friendly_hides_codes():
    assert werkstatt.friendly("Hallo [#FD01]!\\nNa, [#FC0104]alles gut?\\pJa.") == "Hallo ‹Spieler›! Na, alles gut?\n\nJa."


def test_studio_werkstatt_api(tmp_path, monkeypatch):
    monkeypatch.setenv("GLYPHWERK_HOME", str(tmp_path / "home"))
    from glyphwerk.desk import app
    de_path, en_path = tmp_path / "hack_de.gba", tmp_path / "hack_en.gba"
    de_path.write_bytes(_rom(0))
    en_path.write_bytes(_rom(1))
    hackprofile.create("Testhack", hackprofile.rom_identity(de_path), sprache="de")
    studio = app.Studio()
    handler = type("H", (app.Handler,), {"studio": studio, "sitzung": "tok"})
    httpd = app.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    port = httpd.server_address[1]

    def call(method, path, body=None, raw=False):
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=20)
        data = json.dumps(body).encode() if body is not None else None
        c.request(method, "/api/" + path, body=data, headers={"X-Glyphwerk-Token": "tok", "Host": f"127.0.0.1:{port}"})
        r = c.getresponse()
        out = r.read()
        return r.status, (out.decode("utf-8") if raw else json.loads(out or b"null"))

    try:
        assert call("GET", "werkstatt/status")[0] == 409                        # no ROM yet
        assert call("POST", "rom/open", {"path": str(de_path), "play": False})[0] == 200
        code, s = call("GET", "werkstatt/status")
        assert code == 200 and s["statistik"]["quelle_geladen"] is False and s["quelle"] == {}
        code, s = call("POST", "werkstatt/quelle", {"pfad": str(en_path), "sprache": "en"})
        assert code == 200 and s["quelle"]["sprache"] == "en" and "fehler" not in s["quelle"]
        assert call("POST", "werkstatt/quelle", {"pfad": str(de_path)})[0] == 400       # not the ROM itself
        g = call("GET", "werkstatt/status")[1]["statistik"]["gesamt"]
        assert g["mit_quelle"] >= 8 and g["geprueft"] == 0
        code, t = call("GET", "werkstatt/texte?q=satz")
        assert code == 200 and t["treffer"] == 2 and "einheitlich" in t["zeilen"][0]["befunde"]
        assert call("GET", "werkstatt/texte?q=4000")[1]["zeilen"][0]["text"] == "Hallo ‹Spieler›! Nimm diesen Trank."
        assert call("GET", "werkstatt/texte?q=4000&experte=1")[1]["zeilen"][0]["text"].startswith("Hallo [#FD01]")
        code, d = call("GET", "werkstatt/text/4100")
        assert code == 200 and d["einheitlich"] and len(d["einheitlich"]["varianten"]) == 2
        assert call("GET", "werkstatt/text/4004")[0] == 404
        code, r = call("POST", "werkstatt/bestaetigen", {"adressen": ["4100"], "wer": "Mia"})
        assert code == 200 and r["status"] == {"0004100": "bestaetigt"}
        assert call("POST", "werkstatt/kontext", {"adr": "4100", "felder": {"sprecher": "Oma"}})[0] == 200
        assert call("GET", "werkstatt/texte?q=sprecher:oma")[1]["treffer"] == 1
        code, p = call("GET", "werkstatt/pruefungen?nur=unuebersetzt")
        assert code == 200 and p["zaehler"]["unuebersetzt"] == 1 and p["befunde"][0]["adr"] == "0004300"
        assert call("POST", "werkstatt/gewollt", {"adr": "4300", "pruefung": "unuebersetzt"})[0] == 200
        assert call("GET", "werkstatt/pruefungen")[1]["zaehler"]["unuebersetzt"] == 0
        assert call("POST", "edit", {"table": "texts", "adr": "4200", "text": "Gleicher Satz hier oben."})[0] == 200
        assert call("GET", "werkstatt/text/4200")[1]["status"] == "verbessert"
        assert call("GET", "werkstatt/pruefungen")[1]["zaehler"]["einheitlich"] == 0     # now both say the same
        code, gl = call("POST", "werkstatt/glossar", {"begriffe": [{"quelle": "Potion", "ziel": "Trank"}, {"quelle": "", "ziel": "x"}]})
        assert code == 200 and len(gl["begriffe"]) == 1
        assert call("GET", "werkstatt/pruefungen?nur=glossar")[1]["befunde"][0]["adr"] == "0004600"
        code, ex = call("GET", "werkstatt/export", raw=True)
        lines = [json.loads(x) for x in ex.splitlines()]
        rec = next(x for x in lines if x["id"] == "0004100")
        assert code == 200 and rec["status"] == "bestaetigt" and rec["kontext"]["sprecher"] == "Oma" and rec["bestaetigt_von"] == "Mia"
        stored = json.loads((studio.profile.folder / "werkstatt.json").read_text(encoding="utf-8"))
        assert stored["quelle"]["sprache"] == "en" and stored["texte"]["0004100"]["status"] == "bestaetigt"
    finally:
        httpd.shutdown()
