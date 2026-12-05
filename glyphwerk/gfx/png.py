"""Indexed PNG read/write with the standard library only.

Graphics stay palette-indexed end to end: what an artist edits in Aseprite,
GIMP or Photoshop (indexed mode) maps 1:1 to GBA palette indices. Only
colour type 3 (indexed), bit depths 1/2/4/8, no interlace, are accepted; an
image saved as RGB is refused instead of being guessed back to indices.
"""
from __future__ import annotations

import struct
import zlib
from dataclasses import dataclass

_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_MAX_PIXELS = 4096 * 4096


@dataclass(frozen=True)
class IndexedImage:
    width: int
    height: int
    pixels: bytes  # one palette index per pixel, row-major
    palette: tuple[tuple[int, int, int], ...]

    def __post_init__(self) -> None:
        if self.width < 1 or self.height < 1 or self.width * self.height > _MAX_PIXELS:
            raise ValueError(f"Bad image size {self.width}x{self.height}")
        if len(self.pixels) != self.width * self.height:
            raise ValueError("Pixel count does not match the image size")
        if not 1 <= len(self.palette) <= 256:
            raise ValueError("Palette needs 1 to 256 colours")
        if max(self.pixels) >= len(self.palette):
            raise ValueError(f"Pixel index {max(self.pixels)} outside the {len(self.palette)}-colour palette")

    def at(self, x: int, y: int) -> int:
        return self.pixels[y * self.width + x]


def _chunk(kind: bytes, data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)


def write_png(image: IndexedImage) -> bytes:
    """8-bit indexed PNG; the palette is written exactly as given (no reordering)."""
    rows = b"".join(b"\x00" + image.pixels[y * image.width:(y + 1) * image.width] for y in range(image.height))
    header = struct.pack(">IIBBBBB", image.width, image.height, 8, 3, 0, 0, 0)
    palette = b"".join(bytes(c) for c in image.palette)
    return (_SIGNATURE + _chunk(b"IHDR", header) + _chunk(b"PLTE", palette)
            + _chunk(b"IDAT", zlib.compress(rows, 9)) + _chunk(b"IEND", b""))


def _paeth(a: int, b: int, c: int) -> int:
    p = a + b - c
    pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    return b if pb <= pc else c


def read_png(data: bytes) -> IndexedImage:
    if not data.startswith(_SIGNATURE):
        raise ValueError("Not a PNG file")
    pos, header, palette, idat = len(_SIGNATURE), None, None, bytearray()
    while pos + 8 <= len(data):
        length, kind = struct.unpack(">I4s", data[pos:pos + 8])
        body = data[pos + 8:pos + 8 + length]
        if len(body) != length or struct.unpack(">I", data[pos + 8 + length:pos + 12 + length])[0] != (
                zlib.crc32(kind + body) & 0xFFFFFFFF):
            raise ValueError(f"Damaged PNG chunk {kind!r}")
        if kind == b"IHDR":
            header = struct.unpack(">IIBBBBB", body)
        elif kind == b"PLTE":
            if length % 3:
                raise ValueError("Damaged PNG palette")
            palette = tuple(tuple(body[i:i + 3]) for i in range(0, length, 3))
        elif kind == b"IDAT":
            idat += body
        elif kind == b"IEND":
            break
        pos += 12 + length
    if header is None:
        raise ValueError("PNG has no header")
    width, height, depth, colour, _comp, _filter, interlace = header
    if colour != 3 or palette is None:
        raise ValueError("PNG must be palette-indexed (colour type 3); save it in indexed mode")
    if depth not in (1, 2, 4, 8) or interlace:
        raise ValueError("Unsupported PNG: indexed bit depth 1/2/4/8 without interlace only")
    if width * height > _MAX_PIXELS:
        raise ValueError("PNG is too large")
    stride = (width * depth + 7) // 8
    raw = zlib.decompress(bytes(idat))
    if len(raw) != (stride + 1) * height:
        raise ValueError("PNG image data has the wrong size")
    previous, pixels = bytearray(stride), bytearray()
    for y in range(height):
        kind = raw[y * (stride + 1)]
        line = bytearray(raw[y * (stride + 1) + 1:(y + 1) * (stride + 1)])
        for i in range(stride):
            left = line[i - 1] if i else 0
            up, corner = previous[i], previous[i - 1] if i else 0
            if kind == 1:
                line[i] = (line[i] + left) & 0xFF
            elif kind == 2:
                line[i] = (line[i] + up) & 0xFF
            elif kind == 3:
                line[i] = (line[i] + (left + up) // 2) & 0xFF
            elif kind == 4:
                line[i] = (line[i] + _paeth(left, up, corner)) & 0xFF
            elif kind != 0:
                raise ValueError(f"Unknown PNG filter {kind}")
        previous = line
        per_byte = 8 // depth
        mask = (1 << depth) - 1
        for x in range(width):
            byte = line[x // per_byte]
            shift = (per_byte - 1 - x % per_byte) * depth
            pixels.append((byte >> shift) & mask)
    return IndexedImage(width, height, bytes(pixels), palette)
