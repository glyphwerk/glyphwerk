"""Studio graphics tab: the same answers as 'glyphwerk gfx', on a synthetic screen (no game data)."""

from __future__ import annotations

import hashlib
import json
import struct

import pytest

from glyphwerk.cli import main
from glyphwerk.desk import gfxdesk
from glyphwerk.desk.app import ApiError, Handler
from glyphwerk.gfx.completion import SCHEMA_VERSION
from glyphwerk.gfx.lz77 import compress_lz77, decompress_lz77
from glyphwerk.gfx.png import read_png
from glyphwerk.gfx.screen import Line, alphabet_to_dict, compose_tiles, harvest

SIZE = 256
BACKGROUND, INK, SHADOW = 1, 2, 3
SHEET_SITE = 0x200


def _art(pattern: list[str]) -> tuple[str, ...]:
    """A core-only ``#`` sketch as 16-row art with a one-pixel drop shadow on the right."""
    wide = max(len(row) for row in pattern) + 1
    grid = [["."] * wide for _ in range(16)]
    for y, row in enumerate(pattern):
        for x, cell in enumerate(row):
            if cell == "#":
                grid[y][x] = "1"
                if grid[y][x + 1] == ".":
                    grid[y][x + 1] = "2"
    return tuple("".join(row) for row in grid)


LETTERS = {"A": _art(["##", "#.", "##"]), "B": _art(["###", "#.#"])}


def _draw(pixels: bytearray, top: int, text: str, *, start: int = 8) -> None:
    x = start
    for char in text:
        art = LETTERS[char]
        for dy, row in enumerate(art):
            for dx, cell in enumerate(row):
                if cell != ".":
                    pixels[(top + dy) * SIZE + x + dx] = INK if cell == "1" else SHADOW
        x += len(art[0]) + 1


def _screen() -> tuple[bytearray, bytearray, int, int]:
    """A ROM with one screen record: an LZ77 tile sheet and its tilemap, both 4-byte aligned."""
    pixels = bytearray([BACKGROUND] * (SIZE * SIZE))
    _draw(pixels, 8, "AB")
    _draw(pixels, 32, "BA")
    tiles, tilemap, _added = compose_tiles(pixels, bytes([BACKGROUND * 0x11]) * 32, [0] * 1024, size=SIZE)
    packed, packed_map = compress_lz77(tiles), compress_lz77(tilemap)
    rom = bytearray(b"\xff" * 0x40000)
    sheet = 0x2000
    map_offset = (sheet + len(packed) + 0x80) & ~3
    rom[sheet:sheet + len(packed)] = packed
    rom[map_offset:map_offset + len(packed_map)] = packed_map
    struct.pack_into("<II", rom, SHEET_SITE, 0x08000000 + sheet, 0x08000000 + map_offset)
    return rom, pixels, sheet, map_offset


def _job(sheet: int, map_offset: int, first: str = "AB") -> dict:
    line = {"core": INK, "edge": SHADOW}
    return {"background": BACKGROUND, "space": 6, "start": 8, "gap": 1, "box": [8, 232],
            "jobs": [{"name": "demo", "sheet": hex(sheet), "map": hex(map_offset),
                      "sheet_pointers": [hex(SHEET_SITE)], "map_pointers": [hex(SHEET_SITE + 4)],
                      "lines": [{**line, "top": 8, "text": "AB", "new_text": first},
                                {**line, "top": 32, "text": "BA", "new_text": "BA"}]}]}


def _alphabet(pixels: bytearray) -> dict:
    glyphs, _measured = harvest([Line(8, "AB", "AB", INK, SHADOW), Line(32, "BA", "BA", INK, SHADOW)], pixels)
    return {"alphabet": alphabet_to_dict(glyphs)}


def test_the_inventory_is_the_cli_report_with_the_rom_hash() -> None:
    rom, _pixels, _sheet, _map = _screen()
    data = gfxdesk.inventory(rom)
    assert data["referenced_lz77_assets"] == 2          # the sheet and the tilemap
    assert data["pointer_sites"] == 2
    assert data["rom_sha256"] == hashlib.sha256(rom).hexdigest()
    assert data["rom_size"] == len(rom)
    assert "assets" not in data
    windowed = gfxdesk.inventory(rom, window=(0x100, 0x8000), assets=True)
    assert windowed["window"]["covered"] + windowed["window"]["outside"] == 2
    assert len(windowed["assets"]) == 2


def test_screens_are_found_by_their_shape() -> None:
    rom, _pixels, sheet, map_offset = _screen()
    rows = gfxdesk.screens(rom)
    assert [(r["sheet"], r["map"], r["pointer_site"]) for r in rows] == [(sheet, map_offset, SHEET_SITE)]
    assert rows[0]["tiles"] > 1


def test_the_preview_keeps_every_palette_index() -> None:
    rom, pixels, sheet, map_offset = _screen()
    image = read_png(gfxdesk.screen_preview(rom, sheet, map_offset))
    assert (image.width, image.height) == (SIZE, SIZE)
    assert image.at(8, 8) == INK
    assert image.at(0, 0) == BACKGROUND
    assert bytes(image.pixels) == bytes(pixels)


def test_read_back_matches_and_names_a_wrong_line() -> None:
    rom, pixels, sheet, map_offset = _screen()
    alphabet = _alphabet(pixels)
    good = gfxdesk.read(rom, _job(sheet, map_offset), alphabet)
    assert (good["ok"], good["lines"], good["matched"]) == (True, 2, 2)
    assert [row["read"] for row in good["rows"]] == ["AB", "BA"]
    bad = gfxdesk.read(rom, _job(sheet, map_offset, first="BB"), alphabet["alphabet"])  # inner mapping works too
    assert (bad["ok"], bad["matched"]) == (False, 1)
    assert bad["rows"][0] == {"screen": "demo", "top": 8, "expected": "BB", "read": "AB", "unknown": [], "ok": False}


def test_read_names_a_letter_the_alphabet_does_not_know() -> None:
    rom, pixels, sheet, map_offset = _screen()
    alphabet = _alphabet(pixels)
    del alphabet["alphabet"]["B"]
    data = gfxdesk.read(rom, _job(sheet, map_offset), alphabet)
    assert data["ok"] is False
    assert all(row["unknown"] for row in data["rows"])


def _reports(rom_sha: str) -> dict:
    return {
        "coverage": {"schema_version": SCHEMA_VERSION, "earlier_ocr_window": {"min_bytes": 256, "max_bytes": 32768},
                     "covered_by_earlier_run": 2, "outside_earlier_run": 0, "outside_rendered_by_second_pass": 0,
                     "outside_with_word_sized_area": 0, "outside_readable_as_words": 0, "rom_sha256": rom_sha},
        "objects": {"schema_version": SCHEMA_VERSION, "tables": 0, "frames": 0, "bytes": 0, "tiles_4bpp": 0,
                    "rom_sha256": rom_sha},
        "gate": {"schema_version": SCHEMA_VERSION, "base": "base.gba", "other": "patched.gba", "sites": 2,
                 "counts": {"identical": 1, "moved": 0, "repainted": 1, "rewritten": 0, "dropped": 0, "added": 0},
                 "payload_changed_streams": 1, "unexpected_changes": []},
        "status": {"assets": [{"offset": "0x0002000", "status": "done", "verified": True, "note": "demo"}]},
    }


def test_completion_counts_the_open_rom_when_no_inventory_is_given() -> None:
    rom, _pixels, _sheet, _map = _screen()
    data = gfxdesk.completion(_reports(hashlib.sha256(rom).hexdigest()), rom=rom)
    assert data["record"]["lz77"]["referenced_assets"] == 2
    assert data["record"]["rom_sha256"] == hashlib.sha256(rom).hexdigest()
    assert data["complete"] is data["record"]["graphics_complete"]
    assert data["complete"] is True and data["open"] == []
    assert data["markdown"].strip()


def test_completion_names_what_keeps_it_open() -> None:
    rom, _pixels, _sheet, _map = _screen()
    reports = _reports(hashlib.sha256(rom).hexdigest())
    reports["status"]["assets"][0]["verified"] = False
    data = gfxdesk.completion(reports, rom=rom)
    assert data["complete"] is False
    assert any("offline" in reason for reason in data["open"])


def test_completion_refuses_unknown_and_missing_reports() -> None:
    rom, _pixels, _sheet, _map = _screen()
    reports = _reports("0" * 64)
    with pytest.raises(ValueError, match="no inventory report and no ROM"):
        gfxdesk.completion(reports)
    with pytest.raises(ValueError, match="unknown report"):
        gfxdesk.completion({**reports, "extra": {}}, rom=rom)
    del reports["gate"]
    with pytest.raises(ValueError, match="missing report"):
        gfxdesk.completion(reports, rom=rom)


def _vram_with_sheet(rom: bytearray, sheet: int) -> bytes:
    """A full VRAM image whose first tiles are the decoded sheet, as the PPU would hold them."""
    raw, _stored = decompress_lz77(rom, sheet)
    vram = bytearray(gfxdesk.VRAM_SIZE)
    vram[:len(raw)] = raw
    return bytes(vram)


def test_on_screen_ranks_the_sheet_first_and_proves_it() -> None:
    rom, _pixels, sheet, _map = _screen()
    vram = _vram_with_sheet(rom, sheet)
    ranked = gfxdesk.onscreen(rom, vram)
    assert (ranked["ok"], ranked["screened_streams"]) == (True, 2)
    assert ranked["top"][0]["offset"] == f"0x{sheet:07X}"
    proof = gfxdesk.onscreen(rom, vram, sheet=sheet)
    assert proof["ok"] is True
    assert proof["hits"] == proof["sheet_tiles"] >= 2
    via_pointer = gfxdesk.onscreen(rom, vram, sheet=SHEET_SITE, pointer=True)
    assert (via_pointer["ok"], via_pointer["sheet_offset"]) == (True, f"0x{sheet:07X}")
    assert via_pointer["pointer_site"] == f"0x{SHEET_SITE:07X}"
    empty = bytes(gfxdesk.VRAM_SIZE)
    assert gfxdesk.onscreen(rom, empty, sheet=sheet)["ok"] is False
    assert gfxdesk.onscreen(rom, empty)["ok"] is False


def test_on_screen_gives_the_cli_answer(tmp_path, capsys) -> None:
    rom, _pixels, sheet, _map = _screen()
    vram = _vram_with_sheet(rom, sheet)
    rom_path, vram_path = tmp_path / "rom.gba", tmp_path / "state_VRAM.bin"
    rom_path.write_bytes(rom)
    vram_path.write_bytes(vram)
    for extra, studio in (([], gfxdesk.onscreen(rom, vram)),
                          (["--sheet", hex(sheet)], gfxdesk.onscreen(rom, vram, sheet=sheet)),
                          (["--sheet", hex(SHEET_SITE), "--pointer"],
                           gfxdesk.onscreen(rom, vram, sheet=SHEET_SITE, pointer=True))):
        assert main(["gfx", "on-screen", "--rom", str(rom_path), "--vram", str(vram_path), *extra]) == 0
        cli = json.loads(capsys.readouterr().out)
        assert cli.pop("vram") == str(vram_path)
        assert cli == studio


def test_on_screen_refuses_what_the_cli_refuses() -> None:
    rom, _pixels, sheet, _map = _screen()
    vram = _vram_with_sheet(rom, sheet)
    with pytest.raises(ValueError, match="only work together with a sheet"):
        gfxdesk.onscreen(rom, vram, pointer=True)
    with pytest.raises(ValueError, match="tile size"):
        gfxdesk.onscreen(rom, vram, tile_size=16)
    with pytest.raises(ValueError, match="not a GBA ROM pointer"):
        gfxdesk.onscreen(rom, vram, sheet=0, pointer=True)
    with pytest.raises(ValueError, match="negative"):
        gfxdesk.onscreen(rom, vram, sheet=sheet, min_hits=-1)


class _FakeEmu:
    """Just enough emulator for the live check: running or not, and a VRAM image."""

    def __init__(self, vram: bytes | None) -> None:
        self.core = None if vram is None else object()
        self.vram, self.frame_no = vram, 1234

    def read(self, addr: int, length: int) -> bytes:
        assert (addr, length) == (gfxdesk.VRAM_BASE, gfxdesk.VRAM_SIZE)
        return self.vram


class _FakeStudio:
    def __init__(self, rom: bytes | bytearray, vram: bytes | None = None) -> None:
        self.rom, self.cache, self.emu = rom, {}, _FakeEmu(vram)

    def need_rom(self) -> None:
        if not self.rom:
            raise ApiError("erst eine ROM öffnen", 409)


class _Probe(Handler):
    """The real handler methods without a socket: answers are collected, not sent."""

    def __init__(self, studio: _FakeStudio, body: dict | None = None) -> None:
        self.studio, self._raw, self.out = studio, json.dumps(body or {}).encode(), []

    def _json(self, obj, code: int = 200) -> None:
        self.out.append((code, obj))

    def _send(self, code: int, body: bytes, ctype: str, extra: dict | None = None) -> None:
        self.out.append((code, ctype, body))


def test_the_handlers_answer_from_the_open_rom() -> None:
    rom, pixels, sheet, map_offset = _screen()
    studio = _FakeStudio(rom)
    probe = _Probe(studio)
    probe.api_get_gfx_inventory({})
    assert probe.out[-1][1]["referenced_lz77_assets"] == 2
    probe.api_get_gfx_inventory({"window": "0x100:0x8000"})
    assert probe.out[-1][1]["window"]["covered"] + probe.out[-1][1]["window"]["outside"] == 2
    probe.api_get_gfx_screens({})
    assert probe.out[-1][1]["total"] == 1
    probe.api_get_gfx_screen_png({"sheet": f"{sheet:x}", "map": f"{map_offset:x}"})
    code, ctype, body = probe.out[-1]
    assert (code, ctype) == (200, "image/png") and body.startswith(b"\x89PNG")
    reader = _Probe(studio, {"job": _job(sheet, map_offset), "alphabet": _alphabet(pixels)})
    reader.api_post_gfx_read({})
    assert reader.out[-1][1]["matched"] == 2
    judge = _Probe(studio, {"reports": _reports(hashlib.sha256(rom).hexdigest())})
    judge.api_post_gfx_completion({})
    assert judge.out[-1][1]["complete"] is True


def test_the_handlers_need_an_open_rom_and_whole_inputs() -> None:
    with pytest.raises(ApiError, match="erst eine ROM"):
        _Probe(_FakeStudio(b"")).api_get_gfx_screens({})
    rom, _pixels, _sheet, _map = _screen()
    with pytest.raises(ApiError, match="Job-Datei und Alphabet"):
        _Probe(_FakeStudio(rom), {"job": {}}).api_post_gfx_read({})
    with pytest.raises(ApiError, match="Berichte"):
        _Probe(_FakeStudio(rom), {"reports": []}).api_post_gfx_completion({})


def test_the_live_check_reads_the_running_game() -> None:
    rom, _pixels, sheet, _map = _screen()
    studio = _FakeStudio(rom, _vram_with_sheet(rom, sheet))
    ranking = _Probe(studio)
    ranking.api_post_gfx_on_screen({})
    code, data = ranking.out[-1]
    assert (code, data["ok"], data["vram"], data["frame"]) == (200, True, "live", 1234)
    assert data["rom_sha256"] == hashlib.sha256(rom).hexdigest()
    assert data["top"][0]["offset"] == f"0x{sheet:07X}"
    assert "gfx_streams" in studio.cache                      # the next check skips the scan
    proof = _Probe(studio, {"sheet": f"{sheet:X}", "min_ratio": "1"})
    proof.api_post_gfx_on_screen({})
    assert (proof.out[-1][1]["ok"], proof.out[-1][1]["min_ratio"]) == (True, 1.0)
    pointer = _Probe(studio, {"sheet": f"0x{SHEET_SITE:X}", "pointer": True, "top": "", "min_hits": ""})
    pointer.api_post_gfx_on_screen({})
    assert pointer.out[-1][1]["sheet_offset"] == f"0x{sheet:07X}"


def test_the_live_check_needs_a_running_game() -> None:
    rom, _pixels, _sheet, _map = _screen()
    with pytest.raises(ApiError, match="läuft nicht"):
        _Probe(_FakeStudio(rom)).api_post_gfx_on_screen({})
    with pytest.raises(ApiError, match="erst eine ROM"):
        _Probe(_FakeStudio(b"", bytes(gfxdesk.VRAM_SIZE))).api_post_gfx_on_screen({})


@pytest.mark.parametrize(("method", "path"), [
    ("get", "/api/gfx/inventory"), ("get", "/api/gfx/screens"), ("get", "/api/gfx/screen.png"),
    ("post", "/api/gfx/read"), ("post", "/api/gfx/completion"), ("post", "/api/gfx/on-screen"),
])
def test_every_graphics_route_has_a_handler(method: str, path: str) -> None:
    # The studio router turns /api/a/b.c into api_<method>_a_b_c; a typo would answer 404.
    name = "api_" + method + "_" + path[5:].replace("/", "_").replace("-", "_").replace(".", "_")
    assert callable(getattr(Handler, name, None)), name
