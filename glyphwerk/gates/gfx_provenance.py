"""Gate: every changed graphic is declared, sourced and shown, every other graphic is untouched.

A team that edits graphics keeps a ledger next to its asset manifest::

    {"schema_version": 1, "candidate_sha256": "<sha256 of the candidate ROM>", "changes": [
      {"asset": "menu_caption", "png": "art/menu_caption.png", "png_sha256": "<sha256>",
       "author": "Artist name", "license": "CC-BY-4.0",
       "relocated_to": "0x1632920",                      # only when the block was moved
       "receipt": {"image": "shots/menu_caption.png", "image_sha256": "<sha256>"}}]}

The gate compares the base ROM, the candidate ROM and the ledger:

* the ledger is bound to the exact candidate (``candidate_sha256``);
* each change names a known asset, an author, a license and the edited PNG by hash;
* the candidate holds exactly the pixels of that PNG, with the unchanged palette;
* a relocated block is reached through every pointer listed for the asset;
* a screenshot from the running candidate exists for each change (``receipt``);
* every asset that is not in the ledger is stored and referenced as in the base ROM.

Paths are relative to the evidence directory and may not leave it.
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, replace
from pathlib import Path

from glyphwerk.gfx.asset import Asset, _stored, decode_tiles
from glyphwerk.gfx.png import read_png

ROM_BASE = 0x08000000
_SHA = re.compile(r"[0-9a-f]{64}")


@dataclass(frozen=True)
class ProvenanceFinding:
    asset: str
    code: str
    message: str


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _offset(value: int | str) -> int:
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    if isinstance(value, str) and re.fullmatch(r"0x[0-9a-fA-F]+", value):
        return int(value, 16)
    raise ValueError(f"Invalid offset: {value!r}")


def _evidence(directory: Path, relative: object) -> Path | None:
    if not isinstance(relative, str) or not relative:
        return None
    path = (directory / relative).resolve()
    if not path.is_relative_to(directory) or path.suffix.lower() != ".png" or not path.is_file():
        return None
    return path


def _pinned_png(directory: Path, path_value: object, sha_value: object) -> tuple[bytes | None, str | None]:
    path = _evidence(directory, path_value)
    if path is None:
        return None, "missing, not a PNG or outside the evidence directory"
    data = path.read_bytes()
    if not data.startswith(b"\x89PNG\r\n\x1a\n"):
        return None, "not a PNG file"
    if not isinstance(sha_value, str) or not _SHA.fullmatch(sha_value) or _sha(data) != sha_value:
        return None, "SHA-256 differs from the ledger"
    return data, None


def _pointer_word(offset: int) -> bytes:
    return (ROM_BASE + offset).to_bytes(4, "little")


def check_provenance(base: bytes, candidate: bytes, assets: dict[str, Asset], ledger: dict,
                     evidence_dir: str | Path) -> list[ProvenanceFinding]:
    if ledger.get("schema_version") != 1:
        raise ValueError("Unsupported ledger schema_version")
    changes = ledger.get("changes")
    if not isinstance(changes, list):
        raise ValueError("Ledger needs a 'changes' list")
    directory = Path(evidence_dir).resolve()
    findings: list[ProvenanceFinding] = []

    def add(asset: str, code: str, message: str) -> None:
        findings.append(ProvenanceFinding(asset, code, message))

    if ledger.get("candidate_sha256") != _sha(candidate):
        add("*", "candidate-pin", "candidate_sha256 does not match the candidate ROM; receipts belong to another build")

    declared: set[str] = set()
    for row in changes:
        name = row.get("asset") if isinstance(row, dict) else None
        if not isinstance(name, str) or name not in assets:
            add(str(name), "unknown-asset", "Not in the asset manifest")
            continue
        if name in declared:
            add(name, "duplicate-change", "Declared more than once")
            continue
        declared.add(name)
        item = assets[name]
        for field in ("author", "license"):
            if not isinstance(row.get(field), str) or not row[field].strip():
                add(name, "missing-provenance", f"'{field}' is required")

        png, problem = _pinned_png(directory, row.get("png"), row.get("png_sha256"))
        if problem:
            add(name, "png", f"Edited PNG: {problem}")
        receipt = row.get("receipt") if isinstance(row.get("receipt"), dict) else {}
        _, problem = _pinned_png(directory, receipt.get("image"), receipt.get("image_sha256"))
        if problem:
            add(name, "receipt", f"Screenshot from the candidate: {problem}")

        location = item.offset
        if row.get("relocated_to") is not None:
            location = _offset(row["relocated_to"])
            if not item.pointers:
                add(name, "pointer", "Relocated, but the manifest lists no pointers to rewrite")
        wrong = [p for p in item.pointers if candidate[p:p + 4] != _pointer_word(location)]
        if wrong:
            add(name, "pointer", "Pointer at " + ", ".join(f"{p:#x}" for p in wrong) + f" does not reach {location:#x}")

        if item.palette_offset is not None:
            size = 2 * item.colours
            span = slice(item.palette_offset, item.palette_offset + size)
            if candidate[span] != base[span]:
                add(name, "palette", "Palette bytes changed; edit pixels, not colours")

        if png is not None:
            try:
                _, data = _stored(candidate, replace(item, offset=location))
                pixels = decode_tiles(data, item.bpp, item.width_tiles, item.height_tiles)
            except ValueError as exc:
                add(name, "pixels", f"Cannot read the asset from the candidate: {exc}")
            else:
                image = read_png(png)
                if (image.width, image.height) != (item.width_tiles * 8, item.height_tiles * 8):
                    add(name, "pixels", f"PNG is {image.width}x{image.height}, the asset is "
                                        f"{item.width_tiles * 8}x{item.height_tiles * 8}")
                elif image.pixels != pixels:
                    changed = sum(a != b for a, b in zip(image.pixels, pixels))
                    add(name, "pixels", f"Candidate differs from the declared PNG in {changed} pixels")
                else:
                    _, original = _stored(base, item)
                    if original == data:
                        add(name, "no-change", "Declared as changed, but the candidate holds the base graphic")

    for name, item in assets.items():
        if name in declared:
            continue
        try:
            stored_base, _ = _stored(base, item)
            stored_candidate, _ = _stored(candidate, item)
        except ValueError as exc:
            add(name, "undeclared-change", f"Cannot read the asset: {exc}")
            continue
        if stored_candidate != stored_base:
            add(name, "undeclared-change", "Stored bytes differ from the base ROM, but the ledger has no entry")
        moved = [p for p in item.pointers if candidate[p:p + 4] != base[p:p + 4]]
        if moved:
            add(name, "undeclared-change", "Pointer changed at " + ", ".join(f"{p:#x}" for p in moved))
        if item.palette_offset is not None:
            span = slice(item.palette_offset, item.palette_offset + 2 * item.colours)
            if candidate[span] != base[span]:
                add(name, "undeclared-change", "Palette bytes differ from the base ROM")
    return findings
