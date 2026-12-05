"""Graphics import: runtime-recoloured palette indices and safe relocation of grown LZ77 blocks (synthetic data only).

Background: a translated shop sign looked right by day and turned yellow at night, because its letters used the
palette index the day/night system swaps for lit windows. ``runtime_indices`` makes that class of bug impossible
to import; ``relocate_to`` moves a block that no longer fits and rewrites its pointers.
"""
import json
import random

import pytest

from glyphwerk.cli import main
from glyphwerk.gfx import asset as gfx
from glyphwerk.gfx.lz77 import compress_lz77, decompress_lz77
from glyphwerk.gfx.png import IndexedImage, write_png
from glyphwerk.rom.operations import apply_operations

LZ_OFF, PTR_OFF, FREE_OFF = 0x800, 0x300, 0x1800


def make_rom():
    rom = bytearray(0x2000)
    pixels = bytes(((x // 2) + y) % 4 for y in range(16) for x in range(32))
    packed = compress_lz77(gfx.encode_tiles(pixels, 4, 4, 2))
    rom[LZ_OFF:LZ_OFF + len(packed)] = packed
    rom[LZ_OFF + len(packed):LZ_OFF + len(packed) + 8] = b"\x42" * 8  # the next block follows directly
    rom[PTR_OFF:PTR_OFF + 4] = (0x08000000 + LZ_OFF).to_bytes(4, "little")
    rom[FREE_OFF - 0x40:] = b"\xff" * (len(rom) - FREE_OFF + 0x40)
    return bytes(rom)


def _noise(seed, colours, count):
    rng = random.Random(seed)
    return bytes(rng.randrange(colours) for _ in range(count))


def sign(**extra):
    return gfx.Asset("sign", LZ_OFF, 4, 4, 2, "lz77", pointers=(PTR_OFF,), **extra)


def test_runtime_index_is_refused_but_existing_pixels_may_stay():
    rom = make_rom()
    item = sign(runtime_indices=(15,))
    image = gfx.export_image(rom, item)
    lit = bytearray(image.pixels)
    lit[5] = 15
    with pytest.raises(ValueError, match="recolours at runtime"):
        gfx.import_image(rom, item, IndexedImage(image.width, image.height, bytes(lit), image.palette))
    calm = bytearray(image.pixels)
    calm[5] = 12
    assert gfx.import_image(rom, item, IndexedImage(image.width, image.height, bytes(calm), image.palette),
                            relocate_to=FREE_OFF)
    with pytest.raises(ValueError, match="runtime_indices"):
        gfx.Asset.from_dict({"name": "x", "offset": "0x10", "bpp": 4, "width_tiles": 1, "height_tiles": 1,
                             "runtime_indices": [16]})


def test_grown_block_is_relocated_with_pointer_update():
    rom = make_rom()
    item = sign()
    image = gfx.export_image(rom, item)
    noise = _noise(3, 16, len(image.pixels))
    edited = IndexedImage(image.width, image.height, noise, image.palette)
    with pytest.raises(ValueError, match="relocate-to"):
        gfx.import_image(rom, item, edited)
    ops = gfx.import_image(rom, item, edited, relocate_to=FREE_OFF)
    patched, _ = apply_operations(rom, gfx.operations_file(rom, ops))
    assert patched[LZ_OFF:FREE_OFF - 0x40] == rom[LZ_OFF:FREE_OFF - 0x40]  # old block and its neighbour untouched
    assert int.from_bytes(patched[PTR_OFF:PTR_OFF + 4], "little") == 0x08000000 + FREE_OFF
    raw, _ = decompress_lz77(patched, FREE_OFF)
    assert gfx.decode_tiles(raw, 4, 4, 2) == noise


@pytest.mark.parametrize("target, reason", [(FREE_OFF + 2, "aligned"), (FREE_OFF - 0x38, "FF before and after"),
                                            (0x100, "FF before and after")])
def test_relocation_refuses_unsafe_targets(target, reason):
    rom = make_rom()
    image = gfx.export_image(rom, sign())
    noise = _noise(4, 16, len(image.pixels))
    with pytest.raises(ValueError, match=reason):
        gfx.import_image(rom, sign(), IndexedImage(image.width, image.height, noise, image.palette),
                         relocate_to=target)
    with pytest.raises(ValueError, match="pointers"):
        gfx.import_image(rom, gfx.Asset("bare", LZ_OFF, 4, 4, 2, "lz77"),
                         IndexedImage(image.width, image.height, noise, image.palette), relocate_to=FREE_OFF)


def test_cli_relocate_to(tmp_path, capsys):
    rom = make_rom()
    (tmp_path / "game.gba").write_bytes(rom)
    manifest = {"schema_version": 1, "assets": [{"name": "sign", "offset": hex(LZ_OFF), "bpp": 4, "width_tiles": 4,
                                                 "height_tiles": 2, "compression": "lz77",
                                                 "pointers": [hex(PTR_OFF)], "runtime_indices": [15]}]}
    (tmp_path / "gfx.json").write_text(json.dumps(manifest), encoding="utf-8")
    image = gfx.export_image(rom, sign())
    noise = _noise(5, 15, len(image.pixels))  # never index 15
    (tmp_path / "sign.png").write_bytes(write_png(IndexedImage(image.width, image.height, noise, image.palette)))
    common = ["--rom", str(tmp_path / "game.gba"), "--manifest", str(tmp_path / "gfx.json"), "--name", "sign"]
    assert main(["gfx", "import", *common, "--png", str(tmp_path / "sign.png"), "--out", str(tmp_path / "ops.json"),
                 "--relocate-to", hex(FREE_OFF)]) == 0
    assert json.loads(capsys.readouterr().out)["ops"] == 2
