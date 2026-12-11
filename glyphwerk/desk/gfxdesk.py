"""The studio's graphics tab: inventory, screens, read-back and the completion verdict.

Every function here is a thin, pure wrapper around the graphics modules the CLI
uses, so the studio and ``glyphwerk gfx`` give the same answer for the same ROM:

* :func:`inventory` is ``gfx inventory`` (LZ77 streams, pointer sites, sizes);
* :func:`screens` is ``python -m glyphwerk.gfx.screen --scan`` (sheet + tilemap
  pairs found by their shape);
* :func:`screen_preview` is ``--png`` (one 256x256 grey preview, no emulator);
* :func:`read` is ``--read`` (a job file and an alphabet, line by line);
* :func:`completion` is ``gfx completion`` (five reports, one verdict);
* :func:`onscreen` is ``gfx on-screen``, run on the VRAM of the running game
  instead of a saved ``*_VRAM.bin``.

Nothing is written to disk. Reports come in as parsed JSON, so the browser can
hand over files the user picked without the server opening paths.
"""

from __future__ import annotations

import hashlib
from collections.abc import Sequence

from glyphwerk.gfx import completion as gfx_completion
from glyphwerk.gfx.inventory import SizeWindow, Stream, asset_rows, scan, summarize
from glyphwerk.gfx.lz77 import decompress_lz77
from glyphwerk.gfx.onscreen import TILE_4BPP, TILE_8BPP, check_sheet, rank
from glyphwerk.gfx.screen import (
    TILE_BYTES,
    alphabet_from_dict,
    decode_screen,
    find_screens,
    load_jobs_from_dict,
    read_screens,
    screen_png,
)

#: The four reports a user brings; the inventory can come from the open ROM.
REPORTS = ("inventory", "coverage", "objects", "gate", "status")

#: GBA video RAM, where the PPU reads every tile it draws: 96 KiB from 0x06000000.
VRAM_BASE = 0x06000000
VRAM_SIZE = 0x18000


def inventory(rom: bytes | bytearray, *, window: tuple[int, int] | None = None,
              top: int = 10, assets: bool = False) -> dict:
    """The ``gfx inventory`` report for ``rom``, with the ROM hash completion needs."""
    streams = scan(rom)
    data = summarize(streams, window=SizeWindow(*window) if window else None, top=top)
    data["rom_sha256"] = hashlib.sha256(rom).hexdigest()
    data["rom_size"] = len(rom)
    if assets:
        data["assets"] = asset_rows(streams)
    return data


def screens(rom: bytes | bytearray) -> list[dict]:
    """Every screen record (LZ77 tile sheet + 32x32 tilemap) with its tile count."""
    rows = []
    for ref in find_screens(rom):
        raw, _stored = decompress_lz77(rom, ref.sheet)
        rows.append({"sheet": ref.sheet, "map": ref.map, "pointer_site": ref.pointer_site,
                     "tiles": len(raw) // TILE_BYTES})
    return rows


def screen_preview(rom: bytes | bytearray, sheet: int, map_offset: int) -> bytes:
    """The composed screen as a grey-ramp PNG (palette indices, not game colours)."""
    pixels, _stored, _map_stored = decode_screen(rom, sheet, map_offset)
    return screen_png(pixels)


def read(rom: bytes | bytearray, job: dict, alphabet: dict, *, height: int | None = None) -> dict:
    """Read a job file's lines back from ``rom`` with a harvested alphabet.

    ``alphabet`` is the file ``--check --alphabet`` writes (``{"alphabet": {...}}``)
    or its inner mapping.
    """
    _data, jobs = load_jobs_from_dict(job, "job")
    inner = alphabet.get("alphabet", alphabet) if isinstance(alphabet, dict) else alphabet
    glyphs = alphabet_from_dict(inner, "alphabet")
    if height is None:
        return read_screens(rom, jobs, glyphs)
    return read_screens(rom, jobs, glyphs, height=height)


def completion(reports: dict, *, rom: bytes | bytearray | None = None) -> dict:
    """One verdict from the five reports; the inventory may come from ``rom``.

    Returns the full record plus ``open`` (the reasons the verdict is not
    complete, longest cause first) and the Markdown the CLI writes.
    """
    unknown = sorted(set(reports) - set(REPORTS))
    if unknown:
        raise ValueError(f"unknown report(s): {', '.join(unknown)}")
    parts = dict(reports)
    if "inventory" not in parts:
        if rom is None:
            raise ValueError("no inventory report and no ROM to count one")
        parts["inventory"] = inventory(rom)
    missing = [name for name in REPORTS if name not in parts]
    if missing:
        raise ValueError(f"missing report(s): {', '.join(missing)}")
    record = gfx_completion.build(**{name: parts[name] for name in REPORTS})
    return {"record": record, "complete": record["graphics_complete"],
            "open": gfx_completion.verdict(record), "markdown": gfx_completion.markdown(record)}


def onscreen(rom: bytes | bytearray, vram: bytes, *, sheet: int | None = None, pointer: bool = False,
             sheet_bytes: int | None = None, tile_size: int = TILE_4BPP, min_hits: int | None = None,
             min_ratio: float | None = None, top: int = 10,
             streams: Sequence[Stream] | None = None) -> dict:
    """``gfx on-screen`` on one VRAM image: prove one sheet, or rank every stream.

    With ``sheet`` it is the one-sheet proof (two matching tiles by default);
    without, every LZ77 stream of ``rom`` is ranked by its tiles on screen
    (one tile by default). ``streams`` lets the caller reuse a scan it cached.
    The defaults and the refusals are the CLI's, so both give the same answer.
    """
    if tile_size not in (TILE_4BPP, TILE_8BPP):
        raise ValueError("tile size is 32 (4bpp) or 64 (8bpp)")
    if sheet is None:
        if pointer or sheet_bytes is not None or min_ratio is not None:
            raise ValueError("pointer, sheet_bytes and min_ratio only work together with a sheet")
        return rank(rom, scan(rom) if streams is None else streams, vram, size=tile_size,
                    min_hits=1 if min_hits is None else min_hits, top=top)
    return check_sheet(rom, vram, sheet, pointer=pointer, sheet_bytes=sheet_bytes, size=tile_size,
                       min_hits=2 if min_hits is None else min_hits, min_ratio=min_ratio)
