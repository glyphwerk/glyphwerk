#!/usr/bin/env python3
"""Asset QA demo: catch a graphics bug that a normal build does not notice.

Everything here is synthetic. The script builds a 64 KiB image that uses GBA
addressing (pointers are ``0x08xxxxxx`` words, graphics are BIOS LZ77 streams),
draws its own block-letter sign and icons, and then patches it twice:

* the **careful** patcher repaints the title sign, sees that the German sign
  compresses larger than the English one and moves it to free space,
  rewriting only the pointer the job lists;
* the **careless** patcher writes the larger sign in place. The bytes after
  the old slot belong to the next graphic, the badge icons.

Both builds pass the checks a normal build runs: same file size, the
repainted sign decodes to exactly the pixels the job asked for, and the
existing ``gfx_pointers`` gate finds no retargeted word inside a graphic. Only
the asset diff (``glyphwerk.gfx.assetdiff``) compares what *every* pointer
site resolves to before and after, and it names the damaged badge sheet.

Run::

    python examples/asset_qa_demo/run_demo.py --out asset_qa_demo_out

The output folder gets the three images (``.bin``, not bootable), the two
asset-diff reports and PNG previews. No game data is read or written.
"""
from __future__ import annotations

import argparse
import json
import struct
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from glyphwerk.gates.gfx_pointers import check_gfx_pointers  # noqa: E402
from glyphwerk.gfx.asset import decode_tiles, encode_tiles  # noqa: E402
from glyphwerk.gfx.assetdiff import compare  # noqa: E402
from glyphwerk.gfx.lz77 import compress_lz77, decompress_lz77  # noqa: E402
from glyphwerk.gfx.png import IndexedImage, write_png  # noqa: E402
from glyphwerk.rom.relocate import lz77_stream_length  # noqa: E402

ROM_BASE = 0x08000000
IMAGE_SIZE = 0x10000
POINTER_TABLE = 0x0200
FIRST_STREAM = 0x1000
FREE_SPACE = 0x8000  # everything from here on is 0xFF, the usual free-space fill

TITLE_TILES = (8, 2)  # 64 x 16 px
BADGE_TILES = (4, 1)  # 32 x 8 px
MENU_TILES = (8, 1)  # 64 x 8 px

BACKGROUND, INK, SHADOW = 0, 1, 2
PALETTE = (
    (24, 32, 48), (250, 250, 240), (90, 110, 150), (230, 80, 70),
    (250, 200, 60), (80, 190, 110), (90, 150, 240), (200, 120, 220),
    *((0, 0, 0),) * 8,
)

# A 5x7 block font drawn for this demo. Only the letters the two signs use.
FONT = {
    "A": (".###.", "#...#", "#...#", "#####", "#...#", "#...#", "#...#"),
    "E": ("#####", "#....", "#....", "####.", "#....", "#....", "#####"),
    "I": (".###.", "..#..", "..#..", "..#..", "..#..", "..#..", ".###."),
    "L": ("#....", "#....", "#....", "#....", "#....", "#....", "#####"),
    "N": ("#...#", "##..#", "#.#.#", "#..##", "#...#", "#...#", "#...#"),
    "P": ("####.", "#...#", "#...#", "####.", "#....", "#....", "#...."),
    "S": (".####", "#....", "#....", ".###.", "....#", "....#", "####."),
    "Y": ("#...#", "#...#", ".#.#.", "..#..", "..#..", "..#..", "..#.."),
}


@dataclass(frozen=True)
class Layout:
    """Where the synthetic image keeps its pointers and graphics."""

    title: int
    badges: int
    menu: int
    title_site: int
    badge_sites: tuple[int, int]
    menu_site: int


def sign(text: str) -> bytes:
    """Draw ``text`` centred on a 64x16 sign with a one-pixel drop shadow."""
    width, height = TITLE_TILES[0] * 8, TITLE_TILES[1] * 8
    pixels = bytearray([BACKGROUND]) * (width * height)
    text_px = len(text) * 6 - 1
    left, top = (width - text_px) // 2, (height - 7) // 2
    for index, char in enumerate(text):
        for y, row in enumerate(FONT[char]):
            for x, cell in enumerate(row):
                if cell != "#":
                    continue
                px, py = left + index * 6 + x, top + y
                if px + 1 < width and py + 1 < height and pixels[(py + 1) * width + px + 1] == BACKGROUND:
                    pixels[(py + 1) * width + px + 1] = SHADOW
                pixels[py * width + px] = INK
    return encode_tiles(bytes(pixels), 4, *TITLE_TILES)


def badges() -> bytes:
    """Four 8x8 icons: a ring, a diamond, a cross and a checker, each in its colour."""
    width = BADGE_TILES[0] * 8
    pixels = bytearray(width * 8)
    for icon, colour in enumerate((3, 4, 5, 6)):
        for y in range(8):
            for x in range(8):
                dx, dy = x - 3.5, y - 3.5
                shapes = (
                    6 <= dx * dx + dy * dy <= 14,
                    abs(dx) + abs(dy) <= 4,
                    abs(dx) < 1 or abs(dy) < 1,
                    (x // 2 + y // 2) % 2 == 0,
                )
                if shapes[icon]:
                    pixels[y * width + icon * 8 + x] = colour
    return encode_tiles(bytes(pixels), 4, *BADGE_TILES)


def menu() -> bytes:
    """A framed menu bar, so the image holds a third, untouched graphic."""
    width = MENU_TILES[0] * 8
    pixels = bytearray(width * 8)
    for y in range(8):
        for x in range(width):
            edge = y in (0, 7) or x in (0, width - 1)
            pixels[y * width + x] = SHADOW if edge else 7 if (x + y) % 4 == 0 else BACKGROUND
    return encode_tiles(bytes(pixels), 4, *MENU_TILES)


def build_base() -> tuple[bytes, Layout]:
    """The "English" image: three graphics back to back and a pointer table."""
    image = bytearray(IMAGE_SIZE)
    image[FREE_SPACE:] = b"\xff" * (IMAGE_SIZE - FREE_SPACE)
    offsets = []
    cursor = FIRST_STREAM
    for raw in (sign("PLAY"), badges(), menu()):
        blob = compress_lz77(raw)
        image[cursor:cursor + len(blob)] = blob
        offsets.append(cursor)
        cursor += (len(blob) + 3) & ~3  # streams start 4-byte aligned
    title, badge, menu_offset = offsets
    # Pointer table: title, badges (title screen), menu, badges again (pause screen).
    for slot, target in enumerate((title, badge, menu_offset, badge)):
        struct.pack_into("<I", image, POINTER_TABLE + 4 * slot, ROM_BASE + target)
    layout = Layout(title=title, badges=badge, menu=menu_offset,
                    title_site=POINTER_TABLE,
                    badge_sites=(POINTER_TABLE + 4, POINTER_TABLE + 12),
                    menu_site=POINTER_TABLE + 8)
    return bytes(image), layout


def slot_size(image: bytes, offset: int) -> int:
    """Bytes the stored stream occupies, rounded to the 4-byte alignment."""
    length = lz77_stream_length(image, offset)
    if length is None:
        raise ValueError(f"no LZ77 stream at {offset:#x}")
    return (length + 3) & ~3


def careful_patch(base: bytes, layout: Layout, raw: bytes) -> bytes:
    """Repaint the sign; move it to free space when it no longer fits."""
    image = bytearray(base)
    blob = compress_lz77(raw)
    if len(blob) <= slot_size(base, layout.title):
        image[layout.title:layout.title + len(blob)] = blob
        return bytes(image)
    target = FREE_SPACE
    if image[target:target + len(blob)] != b"\xff" * len(blob):
        raise ValueError("free space is not free")
    image[target:target + len(blob)] = blob
    struct.pack_into("<I", image, layout.title_site, ROM_BASE + target)  # the listed pointer only
    return bytes(image)


def careless_patch(base: bytes, layout: Layout, raw: bytes) -> bytes:
    """Repaint the sign in place, whatever its new size. This is the bug."""
    image = bytearray(base)
    blob = compress_lz77(raw)
    image[layout.title:layout.title + len(blob)] = blob
    return bytes(image)


def normal_build_checks(base: bytes, built: bytes, layout: Layout, raw: bytes) -> dict:
    """What a typical patch build verifies before it ships an image."""
    pointer = struct.unpack_from("<I", built, layout.title_site)[0] - ROM_BASE
    decoded, _consumed = decompress_lz77(built, pointer)
    checks = {
        "same_size": len(built) == len(base),
        "sign_decodes_to_the_job_pixels": decoded == raw,
        "gfx_pointers_gate_clean": not check_gfx_pointers(base, built),
    }
    return {"ok": all(checks.values()), **checks}


def preview(raw: bytes, tiles: tuple[int, int], path: Path, *, scale: int = 4) -> None:
    """Write the tiles as an indexed PNG, each pixel ``scale`` times larger."""
    width, height = tiles[0] * 8, tiles[1] * 8
    pixels = decode_tiles(raw, 4, *tiles)
    big = bytearray()
    for y in range(height):
        row = b"".join(bytes([pixels[y * width + x]]) * scale for x in range(width))
        big += row * scale
    image = IndexedImage(width * scale, height * scale, bytes(big), PALETTE)
    path.write_bytes(write_png(image))


def badge_view(image: bytes, layout: Layout) -> bytes | None:
    """What the badge pointer decodes to, or ``None`` when it no longer decodes."""
    if lz77_stream_length(image, layout.badges) is None:
        return None
    raw, _consumed = decompress_lz77(image, layout.badges)
    return raw


def run(out: Path) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    base, layout = build_base()
    german = sign("SPIELEN")
    good = careful_patch(base, layout, german)
    bad = careless_patch(base, layout, german)

    builds = {}
    for name, image in (("careful", good), ("careless", bad)):
        (out / f"{name}.bin").write_bytes(image)
        report = compare(base, image, expect=[layout.title], strict=True)
        (out / f"assetdiff_{name}.json").write_text(
            json.dumps(report, indent=2) + "\n", encoding="utf-8", newline="\n")
        builds[name] = {
            "normal_build": normal_build_checks(base, image, layout, german),
            "assetdiff_ok": report["ok"],
            "counts": report["counts"],
            "unexpected_changes": report["unexpected_changes"],
            "dropped_sites": [row["site"] for row in report["samples"]["dropped"]],
        }
    (out / "base.bin").write_bytes(base)

    preview(sign("PLAY"), TITLE_TILES, out / "title_en.png")
    preview(german, TITLE_TILES, out / "title_de.png")
    preview(badges(), BADGE_TILES, out / "badges_base.png")
    damaged = badge_view(bad, layout)
    if damaged is not None and len(damaged) >= len(badges()):
        preview(damaged[:len(badges())], BADGE_TILES, out / "badges_careless.png")

    return {
        "layout": {"title": hex(layout.title), "badges": hex(layout.badges),
                   "menu": hex(layout.menu),
                   "badge_sites": [hex(site) for site in layout.badge_sites]},
        "sign_bytes": {"english": slot_size(base, layout.title),
                       "german": len(compress_lz77(german))},
        "badges_decode_after_careless_patch": damaged is not None,
        **builds,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, default=Path("asset_qa_demo_out"),
                        help="folder for the images, reports and previews")
    args = parser.parse_args(argv)
    summary = run(args.out)

    careful, careless = summary["careful"], summary["careless"]
    print(f"English sign: {summary['sign_bytes']['english']} bytes in its slot; "
          f"German sign: {summary['sign_bytes']['german']} bytes compressed")
    for name, row in (("careful", careful), ("careless", careless)):
        normal = "pass" if row["normal_build"]["ok"] else "FAIL"
        diff = "pass" if row["assetdiff_ok"] else "FAIL"
        print(f"{name:9} build: normal checks {normal}, asset diff {diff}  "
              f"counts={row['counts']}")
    if careless["dropped_sites"] or careless["unexpected_changes"]:
        print("asset diff names: dropped sites " + (", ".join(careless["dropped_sites"]) or "-")
              + "; undeclared changes " + (", ".join(careless["unexpected_changes"]) or "-"))

    expected = (careful["normal_build"]["ok"] and careful["assetdiff_ok"]
                and careless["normal_build"]["ok"] and not careless["assetdiff_ok"])
    (args.out / "summary.json").write_text(json.dumps(summary, indent=2) + "\n",
                                           encoding="utf-8", newline="\n")
    print("DEMO GREEN" if expected else "DEMO RED: the asset diff did not separate the builds")
    return 0 if expected else 1


if __name__ == "__main__":
    raise SystemExit(main())
