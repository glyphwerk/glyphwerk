"""Create and verify a distributable release: one BPS patch plus a JSON index.

A release is what a player downloads, not a ROM. The patch is a release
artifact: keep it in your release storage (GitHub Releases, a static host, your
web patcher's ``releases/`` folder), never commit it to the repository, and
never commit the patched ROM either.

The index is deliberately static and deterministic so a web patcher can ship it
as a single JSON file and fetch patches relative to it.
"""
from __future__ import annotations

import hashlib
import json
import struct
import zlib
from pathlib import Path

from glyphwerk.porter.bps import LEGACY_NOTE, BpsError, decode_bps, encode_bps, is_legacy_bps

SCHEMA_VERSION = 1


def _md5(data: bytes) -> str:
    return hashlib.md5(data).hexdigest()  # noqa: S324 - identity check, not security


def _sha1(data: bytes) -> str:
    return hashlib.sha1(data).hexdigest()  # noqa: S324 - identity check, not security


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _crc32(data: bytes) -> str:
    return f"{zlib.crc32(data) & 0xFFFFFFFF:08x}"


def _slug(value: str) -> str:
    cleaned = "".join(ch if ch.isalnum() or ch in "-._" else "-" for ch in value.strip())
    cleaned = "-".join(part for part in cleaned.split("-") if part)
    if not cleaned:
        raise ValueError("release id must contain at least one letter or digit")
    return cleaned


def load_index(path: str | Path) -> dict:
    p = Path(path)
    if not p.exists():
        return {"schema_version": SCHEMA_VERSION, "releases": []}
    data = json.loads(p.read_text(encoding="utf-8"))
    if data.get("schema_version") != SCHEMA_VERSION or not isinstance(data.get("releases"), list):
        raise ValueError(f"{p} is not a Glyphwerk release index (schema {SCHEMA_VERSION})")
    return data


def _find(index: dict, release_id: str, version: str | None) -> int:
    for i, row in enumerate(index["releases"]):
        if row.get("id") == release_id and (version is None or row.get("version") == version):
            return i
    return -1


def create_release(
    base_rom: str | Path,
    patched_rom: str | Path,
    out_dir: str | Path,
    *,
    release_id: str,
    name: str,
    version: str,
    language: str = "de",
    base_label: str = "",
    project: str = "",
    notes: str = "",
    released: str | None = None,
    patch_format: str = "bps",
) -> dict:
    """Write ``<id>-<version>.bps`` and merge an entry into ``<out_dir>/index.json``."""
    if patch_format != "bps":
        raise ValueError("only the bps patch format is implemented")
    rid = _slug(release_id)
    base = Path(base_rom).read_bytes()
    patched = Path(patched_rom).read_bytes()
    if base == patched:
        raise ValueError("base and patched ROM are identical")
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    metadata = json.dumps({"id": rid, "name": name, "version": version, "format": "bps"},
                          ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    patch = encode_bps(base, patched, metadata=metadata)
    # Prove the encoder before offering the file.
    if decode_bps(base, patch, legacy=False) != patched:
        raise BpsError("encoder produced a patch that does not reproduce the target")
    patch_name = f"{rid}-{version}.bps"
    (out / patch_name).write_bytes(patch)
    entry = {
        "id": rid,
        "name": name,
        "version": version,
        "language": language,
        "format": "bps",
        "patch": {
            "file": patch_name,
            "size": len(patch),
            "sha256": _sha256(patch),
            "crc32": f"{zlib.crc32(patch) & 0xFFFFFFFF:08x}",
        },
        "base": {
            "label": base_label,
            "size": len(base),
            "crc32": _crc32(base),
            "md5": _md5(base),
            "sha1": _sha1(base),
            "sha256": _sha256(base),
        },
        "patched": {
            "size": len(patched),
            "crc32": _crc32(patched),
            "md5": _md5(patched),
            "sha1": _sha1(patched),
            "sha256": _sha256(patched),
        },
    }
    if project:
        entry["project"] = _slug(project)
        entry = {"project": entry.pop("project"), **entry}
    if notes:
        entry["notes"] = notes
    if released:
        entry["released"] = released
    index = load_index(out / "index.json")
    slot = _find(index, rid, version)
    if slot >= 0:
        index["releases"][slot] = entry
    else:
        index["releases"].append(entry)
    index["releases"].sort(key=lambda row: (row.get("id", ""), row.get("version", "")))
    (out / "index.json").write_text(json.dumps(index, ensure_ascii=False, indent=2) + "\n",
                                    encoding="utf-8", newline="\n")
    return entry


def verify_release(base_rom: str | Path, patch_file: str | Path, *,
                   expected_sha256: str | None = None,
                   expected_md5: str | None = None,
                   expected_crc32: str | None = None) -> dict:
    """Apply a patch and report whether the result matches the expected hash."""
    base = Path(base_rom).read_bytes()
    patch = Path(patch_file).read_bytes()
    try:
        # a shipped patch must work in every patcher, so the pre-#89 format is an error here
        produced = decode_bps(base, patch, legacy=False)
        error = None
    except BpsError as exc:
        produced = b""
        error = LEGACY_NOTE if is_legacy_bps(base, patch) else str(exc)
    sha256 = _sha256(produced) if produced else None
    md5 = _md5(produced) if produced else None
    crc32 = _crc32(produced) if produced else None
    ok = bool(produced) and (expected_sha256 is None or sha256 == expected_sha256)
    ok = ok and (expected_md5 is None or md5 == expected_md5)
    ok = ok and (expected_crc32 is None or crc32 == expected_crc32)
    return {
        "ok": ok and error is None,
        "error": error,
        "patch_size": len(patch),
        "source_sha1": _sha1(base),
        "output_sha256": sha256,
        "output_md5": md5,
        "output_crc32": crc32,
        "expected_sha256": expected_sha256,
        "expected_md5": expected_md5,
        "expected_crc32": expected_crc32,
    }


def release_json_fragment(entry: dict, *, release_url: str = "") -> dict:
    """Map one index entry onto the flat ``release.json`` shape used by patchers.

    The Unbound patch page already reads this shape. ``project`` and
    ``schema_version`` make it usable by more than one project without a second
    schema; a patcher that only knows the old fields keeps working.
    """
    base = entry.get("base", {})
    patched = entry.get("patched", {})
    patch = entry.get("patch", {})
    fragment = {
        "schema_version": SCHEMA_VERSION,
        "project": entry.get("project", ""),
        "version": entry.get("version", ""),
        "name": entry.get("name", ""),
        "base": base.get("label", ""),
        "baseSize": base.get("size"),
        "baseMd5": base.get("md5", ""),
        "baseCrc32": base.get("crc32", ""),
        "baseSha1": base.get("sha1", ""),
        "baseSha256": base.get("sha256", ""),
        "outputSize": patched.get("size"),
        "outputMd5": patched.get("md5", ""),
        "outputCrc32": patched.get("crc32", ""),
        "outputSha1": patched.get("sha1", ""),
        "outputSha256": patched.get("sha256", ""),
        "patch": patch.get("file", ""),
        "patchSize": patch.get("size"),
        "patchSha256": patch.get("sha256", ""),
    }
    if release_url:
        fragment["releaseUrl"] = release_url
    for key in ("notes", "released"):
        if entry.get(key):
            fragment[key] = entry[key]
    return fragment


def patch_header(patch_file: str | Path) -> dict:
    """Read the sizes and metadata of a BPS patch without applying it."""
    data = Path(patch_file).read_bytes()
    if data[:4] != b"BPS1":
        raise BpsError("not a BPS patch")
    from glyphwerk.porter.bps import _read_varint  # local import keeps the public API small

    source_size, pos = _read_varint(data, 4)
    target_size, pos = _read_varint(data, pos)
    metadata_size, pos = _read_varint(data, pos)
    metadata = data[pos : pos + metadata_size]
    source_crc, target_crc, patch_crc = struct.unpack_from("<III", data, len(data) - 12)
    return {
        "source_size": source_size,
        "target_size": target_size,
        "metadata": metadata.decode("utf-8", "replace"),
        "source_crc32": f"{source_crc:08x}",
        "target_crc32": f"{target_crc:08x}",
        "patch_crc32": f"{patch_crc:08x}",
    }
