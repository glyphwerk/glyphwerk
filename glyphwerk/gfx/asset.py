"""Graphics assets: manifest, PNG round trip and labels in the game font.

A manifest lists every graphic a team localises::

    {"schema_version": 1, "rom_sha256": "<sha256 of the ROM>", "assets": [
      {"name": "menu_caption", "offset": "0x1A2B3C", "compression": "lz77", "bpp": 4,
       "width_tiles": 8, "height_tiles": 2, "palette_offset": "0x1A3000",
       "source_sha256": "<sha256 of the stored bytes>", "pointers": ["0x0801234"]}]}

``export_png`` turns an asset into an indexed PNG with the game's palette.
``import_png`` turns an edited PNG back into guarded in-place operations
(``offset``/``expected_hex``/``replace_hex``, the format of ``glyphwerk
operations``). It refuses to write when the size, the palette or the
palette index range changed, or when the re-encoded data would not fit where
the original was stored. ``render_label`` sets text with the game font into a
box of an image, so simple caption changes need no drawing.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path

from glyphwerk.codec.pcs import encode
from glyphwerk.codec.width import FontWidths
from glyphwerk.gfx.lz77 import compress_lz77, decompress_lz77
from glyphwerk.gfx.png import IndexedImage

TILE = 8


def _offset(value: int | str) -> int:
    if type(value) is int:
        return value
    if isinstance(value, str):
        return int(value, 0)
    raise ValueError(f"Invalid offset: {value!r}")


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


@dataclass(frozen=True)
class Asset:
    name: str
    offset: int
    bpp: int
    width_tiles: int
    height_tiles: int
    compression: str | None = None
    palette_offset: int | None = None
    source_sha256: str | None = None
    pointers: tuple[int, ...] = ()
    capacity: int | None = None  # bytes usable at offset; the part after the stored data must be free (00 or FF)
    # palette indices the game recolours at runtime (day/night lights, palette animation): edits may not move pixels onto them
    runtime_indices: tuple[int, ...] = ()

    @classmethod
    def from_dict(cls, row: dict) -> Asset:
        bpp = row.get("bpp")
        if bpp not in (4, 8):
            raise ValueError(f"{row.get('name')}: bpp must be 4 or 8")
        if row.get("compression") not in (None, "lz77"):
            raise ValueError(f"{row.get('name')}: compression must be null or 'lz77'")
        for key in ("width_tiles", "height_tiles"):
            if type(row.get(key)) is not int or not 1 <= row[key] <= 128:
                raise ValueError(f"{row.get('name')}: {key} must be an integer 1..128")
        runtime = row.get("runtime_indices", [])
        if not isinstance(runtime, list) or any(type(i) is not int or not 0 <= i < (16 if bpp == 4 else 256)
                                                for i in runtime):
            raise ValueError(f"{row.get('name')}: runtime_indices must be a list of palette indices")
        return cls(str(row["name"]), _offset(row["offset"]), bpp, row["width_tiles"], row["height_tiles"],
                   row.get("compression"),
                   _offset(row["palette_offset"]) if row.get("palette_offset") is not None else None,
                   row.get("source_sha256"), tuple(_offset(p) for p in row.get("pointers", [])),
                   row.get("capacity"), tuple(runtime))

    @property
    def raw_size(self) -> int:
        return self.width_tiles * self.height_tiles * TILE * TILE * self.bpp // 8

    @property
    def colours(self) -> int:
        return 16 if self.bpp == 4 else 256


def load_manifest(path: str | Path) -> tuple[dict, dict[str, Asset]]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if data.get("schema_version") != 1:
        raise ValueError("Unsupported manifest schema_version")
    assets = {}
    for row in data.get("assets", []):
        asset = Asset.from_dict(row)
        if asset.name in assets:
            raise ValueError(f"Duplicate asset name {asset.name}")
        assets[asset.name] = asset
    return data, assets


# --- tiles and palettes -------------------------------------------------------

def decode_tiles(raw: bytes, bpp: int, width_tiles: int, height_tiles: int) -> bytes:
    """GBA tile data (row-major 8x8 tiles) to one palette index per pixel."""
    tile_bytes = TILE * TILE * bpp // 8
    if len(raw) < tile_bytes * width_tiles * height_tiles:
        raise ValueError("Not enough tile data for the asset size")
    width = width_tiles * TILE
    pixels = bytearray(width * height_tiles * TILE)
    for t in range(width_tiles * height_tiles):
        tile = raw[t * tile_bytes:(t + 1) * tile_bytes]
        ox, oy = (t % width_tiles) * TILE, (t // width_tiles) * TILE
        for i in range(TILE * TILE):
            index = (tile[i // 2] >> (4 * (i % 2))) & 0xF if bpp == 4 else tile[i]
            pixels[(oy + i // TILE) * width + ox + i % TILE] = index
    return bytes(pixels)


def encode_tiles(pixels: bytes, bpp: int, width_tiles: int, height_tiles: int) -> bytes:
    width = width_tiles * TILE
    out = bytearray()
    for t in range(width_tiles * height_tiles):
        ox, oy = (t % width_tiles) * TILE, (t // width_tiles) * TILE
        values = [pixels[(oy + i // TILE) * width + ox + i % TILE] for i in range(TILE * TILE)]
        if bpp == 4:
            if max(values) > 15:
                raise ValueError("4bpp tiles only take palette indices 0..15")
            out += bytes(values[i] | (values[i + 1] << 4) for i in range(0, TILE * TILE, 2))
        else:
            out += bytes(values)
    return bytes(out)


def gba_palette(raw: bytes, colours: int) -> tuple[tuple[int, int, int], ...]:
    """BGR555 words to RGB888, scaled so 31 becomes 255."""
    out = []
    for i in range(colours):
        word = raw[2 * i] | raw[2 * i + 1] << 8
        out.append(tuple((((word >> s) & 31) * 255 + 15) // 31 for s in (0, 5, 10)))
    return tuple(out)


def grey_palette(colours: int) -> tuple[tuple[int, int, int], ...]:
    return tuple((v, v, v) for v in (round(255 * i / (colours - 1)) for i in range(colours)))


# --- round trip ----------------------------------------------------------------

def _stored(rom: bytes, asset: Asset) -> tuple[bytes, bytes]:
    """(stored bytes in the ROM, decoded tile data)."""
    if asset.compression == "lz77":
        data, used = decompress_lz77(rom, asset.offset)
        stored = rom[asset.offset:asset.offset + used]
    else:
        stored = rom[asset.offset:asset.offset + asset.raw_size]
        data = stored
    if len(data) < asset.raw_size:
        raise ValueError(f"{asset.name}: stored data is smaller than {asset.width_tiles}x{asset.height_tiles} tiles")
    return stored, data


def describe(rom: bytes, asset: Asset) -> dict:
    """Manifest row with the hashes and sizes measured from this ROM."""
    stored, _ = _stored(rom, asset)
    row = {"name": asset.name, "offset": f"{asset.offset:#x}", "compression": asset.compression, "bpp": asset.bpp,
           "width_tiles": asset.width_tiles, "height_tiles": asset.height_tiles,
           "stored_bytes": len(stored), "source_sha256": _sha(stored),
           "pointers": [f"{p:#x}" for p in asset.pointers]}
    if asset.palette_offset is not None:
        row["palette_offset"] = f"{asset.palette_offset:#x}"
    if asset.capacity is not None:
        row["capacity"] = asset.capacity
    pointer_word = (0x08000000 + asset.offset).to_bytes(4, "little")
    row["pointers_ok"] = all(rom[p:p + 4] == pointer_word for p in asset.pointers)
    return row


def _check_source(rom: bytes, asset: Asset) -> tuple[bytes, bytes]:
    stored, data = _stored(rom, asset)
    if asset.source_sha256 and _sha(stored) != asset.source_sha256:
        raise ValueError(f"{asset.name}: ROM bytes differ from the manifest (source_sha256); wrong ROM or version")
    return stored, data


def palette_of(rom: bytes, asset: Asset) -> tuple[tuple[int, int, int], ...]:
    if asset.palette_offset is None:
        return grey_palette(asset.colours)
    return gba_palette(rom[asset.palette_offset:asset.palette_offset + 2 * asset.colours], asset.colours)


def export_image(rom: bytes, asset: Asset) -> IndexedImage:
    _, data = _check_source(rom, asset)
    pixels = decode_tiles(data, asset.bpp, asset.width_tiles, asset.height_tiles)
    return IndexedImage(asset.width_tiles * TILE, asset.height_tiles * TILE, pixels, palette_of(rom, asset))


RELOCATION_MARGIN = 16  # free FF bytes required before and after a relocated block


def import_image(rom: bytes, asset: Asset, image: IndexedImage, *, relocate_to: int | None = None) -> list[dict]:
    """Guarded operations for an edited image, or ValueError with the reason.

    In place when the data fits (plus free ``capacity``). A grown LZ77 block is moved only when ``relocate_to`` is
    given: the target must be 4-aligned, all FF with a 16-byte FF margin, and the asset must list its ``pointers``,
    which are rewritten. The old block stays untouched, so nothing that still reads it breaks.
    """
    stored, data = _check_source(rom, asset)
    width, height = asset.width_tiles * TILE, asset.height_tiles * TILE
    if (image.width, image.height) != (width, height):
        raise ValueError(f"{asset.name}: image is {image.width}x{image.height}, the asset is {width}x{height}")
    if tuple(image.palette[:asset.colours]) != palette_of(rom, asset)[:len(image.palette)]:
        raise ValueError(f"{asset.name}: palette changed; keep the exported palette (edit pixels, not colours)")
    if max(image.pixels) >= asset.colours:
        raise ValueError(f"{asset.name}: palette index {max(image.pixels)} does not exist in {asset.bpp}bpp")
    if asset.runtime_indices:
        before = decode_tiles(data, asset.bpp, asset.width_tiles, asset.height_tiles)
        moved = sorted({new for old, new in zip(before, image.pixels, strict=True)
                        if new != old and new in asset.runtime_indices})
        if moved:
            raise ValueError(f"{asset.name}: edited pixels use palette index {', '.join(map(str, moved))}, which the "
                             "game recolours at runtime (runtime_indices, e.g. lit windows at night); pick another index")
    tiles = encode_tiles(image.pixels, asset.bpp, asset.width_tiles, asset.height_tiles)
    if tiles == data[:len(tiles)]:
        return []  # same pixels: never rewrite stored bytes just because another compressor would pack them differently
    if asset.compression == "lz77":
        new = compress_lz77(tiles + data[len(tiles):], vram_safe=True)
        room = len(stored)
        if len(new) > room and asset.capacity:
            tail = rom[asset.offset + len(stored):asset.offset + asset.capacity]
            if len(tail) == asset.capacity - len(stored) and len(set(tail)) <= 1 and set(tail) <= {0x00, 0xFF}:
                room = asset.capacity
        if len(new) > room and relocate_to is not None:
            return _relocation_ops(rom, asset, new, relocate_to)
        if len(new) > room:
            raise ValueError(f"{asset.name}: compressed data grows from {len(stored)} to {len(new)} bytes and "
                             f"only {room} are free here; it needs relocation (--relocate-to with listed pointers)")
        old = rom[asset.offset:asset.offset + max(len(stored), len(new))]
        new = new + old[len(new):]
    else:
        old, new = stored, tiles
    if new == old:
        return []
    return _diff_ops(asset, old, new)


def _relocation_ops(rom: bytes, asset: Asset, block: bytes, target: int) -> list[dict]:
    if not asset.pointers:
        raise ValueError(f"{asset.name}: relocation needs the asset's pointers in the manifest")
    if target % 4:
        raise ValueError(f"{asset.name}: relocation target {target:#x} is not 4-byte aligned")
    start, end = target - RELOCATION_MARGIN, target + len(block) + RELOCATION_MARGIN
    if start < 0 or end > len(rom) or rom[start:end] != b"\xff" * (end - start):
        raise ValueError(f"{asset.name}: relocation target {target:#x} needs {len(block)} free bytes plus "
                         f"{RELOCATION_MARGIN} bytes of FF before and after")
    if asset.offset <= target < asset.offset + asset.raw_size or target <= asset.offset < target + len(block):
        raise ValueError(f"{asset.name}: relocation target overlaps the asset")
    want = (0x08000000 + asset.offset).to_bytes(4, "little")
    ops = [{"offset": f"{target:#x}", "expected_hex": "ff" * len(block), "replace_hex": block.hex(),
            "grund": f"gfx {asset.name} (relocated)"}]
    for pointer in asset.pointers:
        if rom[pointer:pointer + 4] != want:
            raise ValueError(f"{asset.name}: pointer at {pointer:#x} does not point to the asset")
        ops.append({"offset": f"{pointer:#x}", "expected_hex": want.hex(),
                    "replace_hex": (0x08000000 + target).to_bytes(4, "little").hex(),
                    "grund": f"gfx {asset.name} pointer"})
    return ops


def _diff_ops(asset: Asset, old: bytes, new: bytes) -> list[dict]:
    """One operation per run of changed bytes (runs closer than 16 bytes are joined)."""
    ops, i = [], 0
    while i < len(old):
        if old[i] == new[i]:
            i += 1
            continue
        start = end = i
        while i < len(old) and (old[i] != new[i] or i - end < 16):
            if old[i] != new[i]:
                end = i
            i += 1
        ops.append({"offset": f"{asset.offset + start:#x}", "expected_hex": old[start:end + 1].hex(),
                    "replace_hex": new[start:end + 1].hex(), "grund": f"gfx {asset.name}"})
    return ops


def operations_file(rom: bytes, ops: list[dict]) -> dict:
    """A complete operations file for ``glyphwerk operations``, with input and output hashes."""
    patched = bytearray(rom)
    for op in ops:
        at = int(op["offset"], 16)
        patched[at:at + len(op["expected_hex"]) // 2] = bytes.fromhex(op["replace_hex"])
    return {"input_sha256": _sha(rom), "output_sha256": _sha(bytes(patched)), "ops": ops}


# --- labels in the game font -----------------------------------------------------

@dataclass(frozen=True)
class FontSheet:
    """Glyphs in PCS order on an indexed sheet: cell ``n`` holds byte ``n``, ``columns`` cells per row."""
    image: IndexedImage
    cell_width: int
    cell_height: int
    columns: int = 16
    background: int = 0

    def glyph(self, byte: int) -> list[list[int]]:
        cx, cy = (byte % self.columns) * self.cell_width, (byte // self.columns) * self.cell_height
        if cy + self.cell_height > self.image.height or cx + self.cell_width > self.image.width:
            raise ValueError(f"Font sheet has no cell for byte {byte:#04x}")
        return [[self.image.at(cx + x, cy + y) for x in range(self.cell_width)] for y in range(self.cell_height)]


def render_label(image: IndexedImage, text: str, box: tuple[int, int, int, int], sheet: FontSheet,
                 widths: FontWidths, *, align: str = "left", colours: dict[int, int] | None = None,
                 background: int | None = 0) -> IndexedImage:
    """Set ``text`` into ``box`` (x, y, w, h) with the game font; refuses text that does not fit.

    ``colours`` maps font sheet indices to image indices (for example text and shadow);
    the sheet's background index stays transparent. ``background`` clears the box first.
    """
    x0, y0, w, h = box
    if x0 < 0 or y0 < 0 or x0 + w > image.width or y0 + h > image.height:
        raise ValueError("Label box is outside the image")
    raw, bad = encode(text)
    if bad:
        raise ValueError(f"Characters not in the game font: {''.join(sorted(set(bad)))}")
    if any(b >= 0xFA for b in raw):
        raise ValueError("Labels take plain text only (no control codes or line breaks)")
    advance = [widths.width_by_byte.get(b, sheet.cell_width) for b in raw]
    total = sum(advance)
    if total > w:
        raise ValueError(f"Label is {total} px wide, the box is {w} px")
    if sheet.cell_height > h:
        raise ValueError(f"Font is {sheet.cell_height} px high, the box is {h} px")
    colours = colours or {}
    pixels = bytearray(image.pixels)
    if background is not None:
        for y in range(y0, y0 + h):
            pixels[y * image.width + x0:y * image.width + x0 + w] = bytes([background]) * w
    x = x0 + {"left": 0, "center": (w - total) // 2, "right": w - total}[align]
    y_top = y0 + (h - sheet.cell_height) // 2
    for byte, step in zip(raw, advance, strict=True):
        for gy, row in enumerate(sheet.glyph(byte)):
            for gx, value in enumerate(row[:step]):
                if value == sheet.background:
                    continue
                target = colours.get(value, value)
                if target >= len(image.palette):
                    raise ValueError(f"Font index {value} maps to {target}, outside the image palette")
                pixels[(y_top + gy) * image.width + x + gx] = target
        x += step
    return IndexedImage(image.width, image.height, bytes(pixels), image.palette)
