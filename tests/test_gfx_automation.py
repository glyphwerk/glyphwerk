"""Graphics automation on synthetic data only (issue #49): manifest, PNG round trip, labels."""
import json
import random
import struct
import zlib

import pytest

from glyphwerk.cli import main
from glyphwerk.codec.width import FontWidths
from glyphwerk.gfx import asset as gfx
from glyphwerk.gfx.lz77 import compress_lz77
from glyphwerk.gfx.png import IndexedImage, read_png, write_png
from glyphwerk.rom.operations import apply_operations

PAL_OFF, RAW_OFF, LZ_OFF, PTR_OFF = 0x1000, 0x400, 0x800, 0x300


def tiles_pattern(width_tiles, height_tiles):
    pixels = bytes(((x // 2) + y) % 4 for y in range(height_tiles * 8) for x in range(width_tiles * 8))
    return pixels, gfx.encode_tiles(pixels, 4, width_tiles, height_tiles)


def make_rom():
    rom = bytearray(0x2000)
    _, raw = tiles_pattern(2, 1)
    rom[RAW_OFF:RAW_OFF + len(raw)] = raw
    _, raw2 = tiles_pattern(4, 2)
    packed = compress_lz77(raw2)
    rom[LZ_OFF:LZ_OFF + len(packed)] = packed
    palette = b"".join(struct.pack("<H", (i * 2) | (i * 2) << 5 | (31 - i) << 10) for i in range(16))
    rom[PAL_OFF:PAL_OFF + 32] = palette
    rom[PTR_OFF:PTR_OFF + 4] = (0x08000000 + LZ_OFF).to_bytes(4, "little")
    return bytes(rom), len(packed)


def assets():
    return {
        "caption": gfx.Asset("caption", RAW_OFF, 4, 2, 1, None, PAL_OFF),
        "packed": gfx.Asset("packed", LZ_OFF, 4, 4, 2, "lz77", PAL_OFF, pointers=(PTR_OFF,), capacity=0x100),
    }


def test_png_round_trip_and_strict_reader():
    image = IndexedImage(3, 2, bytes([0, 1, 2, 2, 1, 0]), ((0, 0, 0), (255, 0, 0), (0, 0, 255)))
    assert read_png(write_png(image)) == image
    rgb = write_png(image).replace(b"IHDR" + struct.pack(">IIBBBBB", 3, 2, 8, 3, 0, 0, 0),
                                   b"IHDR" + struct.pack(">IIBBBBB", 3, 2, 8, 2, 0, 0, 0))
    with pytest.raises(ValueError):
        read_png(rgb)
    with pytest.raises(ValueError, match="outside"):
        IndexedImage(1, 1, bytes([5]), ((0, 0, 0),))


def _png_4bit_with_filters(width, height, values, palette):
    """Hand-made 4-bit PNG using Sub, Up, Average and Paeth filters to exercise the reader."""
    stride = (width + 1) // 2
    rows = [bytes((values[y * width + x] << 4) | (values[y * width + x + 1] if x + 1 < width else 0)
                  for x in range(0, width, 2)) for y in range(height)]
    out, previous = bytearray(), bytes(stride)
    for y, row in enumerate(rows):
        kind = y % 5
        encoded = bytearray()
        for i, value in enumerate(row):
            left = row[i - 1] if i else 0
            up, corner = previous[i], previous[i - 1] if i else 0
            predictor = [0, left, up, (left + up) // 2, None][kind]
            if kind == 4:
                p = left + up - corner
                pa, pb, pc = abs(p - left), abs(p - up), abs(p - corner)
                predictor = left if pa <= pb and pa <= pc else up if pb <= pc else corner
            encoded.append((value - predictor) & 0xFF)
        out += bytes([kind]) + encoded
        previous = row

    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 4, 3, 0, 0, 0))
            + chunk(b"PLTE", b"".join(bytes(c) for c in palette)) + chunk(b"IDAT", zlib.compress(bytes(out)))
            + chunk(b"IEND", b""))


def test_png_reader_handles_4bit_and_all_filters():
    rng = random.Random(7)
    values = bytes(rng.randrange(16) for _ in range(7 * 6))
    palette = tuple((i * 16, i * 8, 255 - i * 16) for i in range(16))
    image = read_png(_png_4bit_with_filters(7, 6, values, palette))
    assert image.pixels == values and image.palette == palette


def test_tiles_and_palette_codecs():
    pixels, raw = tiles_pattern(3, 2)
    assert gfx.decode_tiles(raw, 4, 3, 2) == pixels
    eight = bytes(range(64)) * 2
    assert gfx.decode_tiles(gfx.encode_tiles(eight, 8, 1, 2), 8, 1, 2) == eight
    with pytest.raises(ValueError):
        gfx.encode_tiles(bytes([16]) * 64, 4, 1, 1)
    assert gfx.gba_palette(b"\xff\x7f\x00\x00", 2) == ((255, 255, 255), (0, 0, 0))
    assert gfx.grey_palette(2) == ((0, 0, 0), (255, 255, 255))


@pytest.mark.parametrize("name", ["caption", "packed"])
def test_export_edit_import_apply(name):
    rom, _ = make_rom()
    item = assets()[name]
    image = gfx.export_image(rom, item)
    assert gfx.import_image(rom, item, image) == []
    edited = bytearray(image.pixels)
    edited[0:4] = bytes([9, 9, 9, 9])
    ops = gfx.import_image(rom, item, IndexedImage(image.width, image.height, bytes(edited), image.palette))
    assert ops and all(op["grund"] == f"gfx {name}" for op in ops)
    patched, _ = apply_operations(rom, gfx.operations_file(rom, ops))
    assert gfx.export_image(patched, item).pixels == bytes(edited)
    pinned = gfx.Asset(**{**item.__dict__, "source_sha256": gfx.describe(rom, item)["source_sha256"]})
    with pytest.raises(ValueError, match="source_sha256"):
        gfx.export_image(patched, pinned)


def test_import_refuses_unsafe_changes():
    rom, packed_len = make_rom()
    item = assets()["caption"]
    image = gfx.export_image(rom, item)
    with pytest.raises(ValueError, match="image is"):
        gfx.import_image(rom, item, IndexedImage(8, 8, bytes(64), image.palette))
    other = ((1, 2, 3),) + image.palette[1:]
    with pytest.raises(ValueError, match="palette changed"):
        gfx.import_image(rom, item, IndexedImage(image.width, image.height, image.pixels, other))
    wide = image.palette + ((7, 7, 7),)
    with pytest.raises(ValueError, match="palette index 16"):
        gfx.import_image(rom, item, IndexedImage(image.width, image.height, bytes([16]) * len(image.pixels), wide))
    noisy = gfx.export_image(rom, assets()["packed"])
    rng = random.Random(1)
    noise = bytes(rng.randrange(16) for _ in noisy.pixels)
    with pytest.raises(ValueError, match="relocation"):
        gfx.import_image(rom, assets()["packed"], IndexedImage(noisy.width, noisy.height, noise, noisy.palette))
    tight = gfx.Asset(**{**assets()["packed"].__dict__, "capacity": None})
    edited = bytes([9]) + noisy.pixels[1:]
    with pytest.raises(ValueError, match="only 48 are free"):
        gfx.import_image(rom, tight, IndexedImage(noisy.width, noisy.height, edited, noisy.palette))
    dirty = bytearray(rom)
    dirty[LZ_OFF + packed_len + 4] = 0x42  # the space after the block is in use
    with pytest.raises(ValueError, match="relocation"):
        gfx.import_image(bytes(dirty), assets()["packed"], IndexedImage(noisy.width, noisy.height, edited,
                                                                       noisy.palette))
    assert gfx.describe(rom, assets()["packed"])["stored_bytes"] == packed_len
    assert gfx.describe(rom, assets()["packed"])["pointers_ok"]


def font_sheet():
    # 16 x 16 cells of 8x8; glyph for PCS 0xBB ("A") is a 4x8 bar of index 1, 0xBC ("B") a 5x8 bar of index 2.
    width, height = 16 * 8, 16 * 8
    pixels = bytearray(width * height)
    for byte, (index, bar) in {0xBB: (1, 4), 0xBC: (2, 5)}.items():
        cx, cy = (byte % 16) * 8, (byte // 16) * 8
        for y in range(8):
            for x in range(bar):
                pixels[(cy + y) * width + cx + x] = index
    return IndexedImage(width, height, bytes(pixels), ((0, 0, 0), (255, 255, 255), (128, 128, 128)))


def test_render_label_centres_maps_colours_and_refuses_overflow():
    base = IndexedImage(32, 8, bytes([3]) * 256, tuple((i, i, i) for i in range(8)))
    sheet = gfx.FontSheet(font_sheet(), 8, 8)
    widths = FontWidths({0xBB: 5, 0xBC: 6})
    out = gfx.render_label(base, "AB", (0, 0, 32, 8), sheet, widths, align="center", colours={1: 5, 2: 6})
    row = out.pixels[:32]
    start = (32 - 11) // 2
    assert row[:start] == bytes([0]) * start  # box cleared to background 0
    assert row[start:start + 4] == bytes([5]) * 4 and row[start + 4] == 0  # "A": 4 px ink, 1 px advance gap
    assert row[start + 5:start + 10] == bytes([6]) * 5
    with pytest.raises(ValueError, match="px wide"):
        gfx.render_label(base, "ABABAB", (0, 0, 32, 8), sheet, widths)
    with pytest.raises(ValueError, match="not in the game font"):
        gfx.render_label(base, "A€", (0, 0, 32, 8), sheet, widths)
    with pytest.raises(ValueError, match="outside the image"):
        gfx.render_label(base, "A", (30, 0, 8, 8), sheet, widths)


def test_cli_describe_export_import_label(tmp_path, capsys):
    rom, _ = make_rom()
    (tmp_path / "game.gba").write_bytes(rom)
    manifest = {"schema_version": 1, "assets": [
        {"name": "caption", "offset": hex(RAW_OFF), "bpp": 4, "width_tiles": 2, "height_tiles": 1,
         "palette_offset": hex(PAL_OFF)},
        {"name": "packed", "offset": hex(LZ_OFF), "compression": "lz77", "bpp": 4, "width_tiles": 4,
         "height_tiles": 2, "palette_offset": hex(PAL_OFF), "pointers": [hex(PTR_OFF)]}]}
    (tmp_path / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    common = ["--rom", str(tmp_path / "game.gba"), "--manifest", str(tmp_path / "manifest.json")]
    assert main(["gfx", "describe", *common]) == 0
    assert json.loads(capsys.readouterr().out)["ok"] is True
    png = tmp_path / "caption.png"
    assert main(["gfx", "export", *common, "--name", "caption", "--out", str(png)]) == 0
    capsys.readouterr()
    (tmp_path / "sheet.png").write_bytes(write_png(font_sheet()))
    widths = tmp_path / "widths.json"
    widths.write_text(json.dumps({"width_by_byte": {"BB": 5, "BC": 6}}), encoding="utf-8")
    labelled = tmp_path / "labelled.png"
    assert main(["gfx", "label", "--png", str(png), "--font-sheet", str(tmp_path / "sheet.png"), "--cell", "8x8",
                 "--font-widths", str(widths), "--text", "BA", "--box", "0,0,16,8", "--map", "1:7,2:8",
                 "--out", str(labelled)]) == 0
    capsys.readouterr()
    ops = tmp_path / "ops.json"
    assert main(["gfx", "import", *common, "--name", "caption", "--png", str(labelled), "--out", str(ops)]) == 0
    assert json.loads(capsys.readouterr().out)["ops"] >= 1
    assert main(["operations", "--base", str(tmp_path / "game.gba"), "--operations", str(ops)]) in (0, 1)


def test_unchanged_pixels_never_rewrite_foreign_compression():
    _, raw = tiles_pattern(2, 1)
    literal = bytearray(b"\x10" + len(raw).to_bytes(3, "little"))  # literal-only LZ77, as another tool might write
    for i in range(0, len(raw), 8):
        literal += b"\x00" + raw[i:i + 8]
    rom = bytearray(0x1000)
    rom[0x400:0x400 + len(literal)] = literal
    item = gfx.Asset("other", 0x400, 4, 2, 1, "lz77")
    image = gfx.export_image(bytes(rom), item)
    assert gfx.import_image(bytes(rom), item, image) == []
