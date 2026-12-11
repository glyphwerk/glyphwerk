"""The studio's graphics tab: inventory, screens, read-back and the completion verdict.

Every function here is a thin, pure wrapper around the graphics modules the CLI
uses, so the studio and ``glyphwerk gfx`` give the same answer for the same ROM:

* :func:`inventory` is ``gfx inventory`` (LZ77 streams, pointer sites, sizes);
* :func:`screens` is ``python -m glyphwerk.gfx.screen --scan`` (sheet + tilemap
  pairs found by their shape);
* :func:`screen_preview` is ``--png`` (one 256x256 grey preview, no emulator);
* :func:`read` is ``--read`` (a job file and an alphabet, line by line);
* :func:`completion` is ``gfx completion`` (five reports, one verdict).

Nothing is written to disk. Reports come in as parsed JSON, so the browser can
hand over files the user picked without the server opening paths.
"""

from __future__ import annotations

import hashlib

from glyphwerk.gfx import completion as gfx_completion
from glyphwerk.gfx.inventory import SizeWindow, asset_rows, scan, summarize
from glyphwerk.gfx.lz77 import decompress_lz77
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
