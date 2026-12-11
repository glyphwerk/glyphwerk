"""Save hopping: find every save in a folder and say what is in it and whether it fits the loaded ROM.

Gen-3 saves (FireRed/LeafGreen/Emerald and engine hacks on them such as CFRU) are 4 KiB sectors with a footer:
``u16 id, u16 checksum, u32 signature 0x08012025, u32 save counter`` at 0xFF4. Two slots of 14 sectors; the
slot with the higher counter is the current one. Section 0 holds the player (name, gender, ID, play time),
sections 1-4 the first save block (position, map, money).

mGBA savestates (``.ss0``-``.ss9``, raw or PNG with a ``gbAs`` chunk) carry the CRC32 of their ROM, so they can
be matched exactly.
"""

from __future__ import annotations

import struct
import zlib
from pathlib import Path

from glyphwerk.codec.pcs import decode

SIG = 0x08012025
SIG_CFRU = 0x01121999  # CFRU (Unbound and other CFRU hacks) writes its own sector signature
SIGS = (SIG, SIG_CFRU)
SECTOR = 0x1000
SAVE_EXT = {".sav", ".srm", ".sa1", ".sa2", ".fla", ".sav1", ".sav2"}
STATE_EXT = {f".ss{i}" for i in range(10)} | {".state", ".mgbastate"}
MAX_FILES = 4000


def _sector(data: bytes, i: int):
    s = data[i * SECTOR:(i + 1) * SECTOR]
    if len(s) < SECTOR:
        return None
    sid, chk, sig, counter = struct.unpack_from("<HHII", s, 0xFF4)
    if sig not in SIGS:
        return None
    return sid, chk, counter, s, sig


def _checksum(body: bytes, size: int) -> int:
    total = sum(struct.unpack_from(f"<{size // 4}I", body, 0)) & 0xFFFFFFFF
    return ((total >> 16) + total) & 0xFFFF


SECTION_SIZE = {0: 0xF24, 4: 0xD98, 13: 0x450}  # the rest: 0xF80 (FRLG); checked loosely below


def read_save(data: bytes) -> dict:
    """What a Gen-3 save holds. Never raises on junk: returns {'gen3': False, ...} instead."""
    info: dict = {"gen3": False, "size": len(data)}
    if len(data) < 14 * SECTOR:
        info["why"] = "zu klein für einen Gen-3-Spielstand"
        return info
    slots = {}
    for slot in (0, 1):
        found = {}
        for i in range(14):
            sec = _sector(data, slot * 14 + i)
            if sec:
                found[sec[0]] = sec
        if found:
            counter = max(v[2] for v in found.values())
            slots[slot] = (counter, found)
    if not slots:
        info["why"] = "keine Sektor-Signatur 08012025 oder 01121999 (CFRU)"
        return info
    slot, (counter, found) = max(slots.items(), key=lambda kv: kv[1][0])
    good = 0
    cfru = any(v[4] == SIG_CFRU for v in found.values())
    for sid, (_, chk, _, s, sig) in found.items():
        sizes = [SECTION_SIZE.get(sid, 0xF80)]
        if sig == SIG_CFRU:
            sizes.append(0xFF0)  # CFRU sums the whole sector body for the sections it grew
        if any(_checksum(s, n) == chk for n in sizes):
            good += 1
    info.update({"gen3": True, "slot": slot, "counter": counter, "sections": len(found), "checksums_ok": good,
                 "engine": "cfru" if cfru else "vanilla",
                 "extra_sectors": sum(1 for i in range(28, 32) if _sector(data, i))})
    if 0 in found:
        s0 = found[0][3]
        info["player"] = decode(s0[0:8].split(b"\xff")[0]) if s0[0] != 0xFF else ""
        info["gender"] = "w" if s0[8] else "m"
        info["trainer_id"] = struct.unpack_from("<H", s0, 0xA)[0]  # only the public half
        h, m, sec = struct.unpack_from("<HBB", s0, 0xE)
        info["play_time"] = f"{h}:{m:02d}:{sec:02d}"
        info["play_minutes"] = h * 60 + m
        info["game_code_field"] = struct.unpack_from("<I", s0, 0xAC)[0]  # 1 on FireRed/LeafGreen
        key = struct.unpack_from("<I", s0, 0xF20)[0]
        if 1 in found:
            s1 = found[1][3]
            x, y = struct.unpack_from("<hh", s1, 0)
            info["map"] = f"{s1[4]}.{s1[5]}"
            info["pos"] = [x, y]
            money = struct.unpack_from("<I", s1, 0x290)[0] ^ key
            if money <= 9999999:
                info["money"] = money
    info["family"] = "FRLG" if info.get("game_code_field") == 1 else "RSE/andere"
    return info


def read_state_header(data: bytes) -> dict:
    """ROM CRC32, title and code from an mGBA savestate (raw or PNG)."""
    raw = data
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        pos, raw = 8, b""
        while pos + 8 <= len(data):
            n, kind = struct.unpack_from(">I4s", data, pos)
            if kind == b"gbAs":
                try:
                    raw = zlib.decompress(data[pos + 8:pos + 8 + n])
                except zlib.error:
                    raw = b""
                break
            pos += 12 + n
    if len(raw) < 0x20:
        return {"state": False}
    crc = struct.unpack_from("<I", raw, 8)[0]
    title = raw[0x10:0x1C].split(b"\0")[0].decode("ascii", "replace")
    code = raw[0x1C:0x20].decode("ascii", "replace")
    return {"state": True, "crc32": f"{crc:08x}", "title": title, "code": code, "raw": raw}


def scan(folder: str | Path, rom_crc32: int | None = None, rom_stem: str | None = None, depth: int = 4) -> list[dict]:
    """Every save and savestate below ``folder``. 'fits': 'genau' (state of this ROM), 'ja' (Gen-3 FRLG save),
    'vielleicht' (other Gen-3), 'nein'."""
    root = Path(folder)
    if not root.is_dir():
        raise FileNotFoundError(f"kein Ordner: {root}")
    out: list[dict] = []
    base_depth = len(root.parts)
    for path in sorted(root.rglob("*")):
        if len(out) >= MAX_FILES:
            break
        if len(path.parts) - base_depth > depth or not path.is_file():
            continue
        ext = path.suffix.lower()
        if ext not in SAVE_EXT and ext not in STATE_EXT:
            continue
        try:
            st = path.stat()
            if st.st_size > 2 * 1024 * 1024:
                continue
            data = path.read_bytes()
        except OSError:
            continue
        entry = {"path": str(path), "name": path.name, "folder": str(path.parent.relative_to(root)) if path.parent != root else ".",
                 "size": st.st_size, "mtime": st.st_mtime}
        if ext in STATE_EXT:
            h = read_state_header(data)
            h.pop("raw", None)
            entry.update(kind="state", **h)
            entry["fits"] = "genau" if (h.get("state") and rom_crc32 is not None and h["crc32"] == f"{rom_crc32:08x}") else ("nein" if h.get("state") and rom_crc32 is not None else "vielleicht")
        else:
            info = read_save(data)
            entry.update(kind="save", **info)
            if not info["gen3"]:
                entry["fits"] = "nein"
            elif info.get("family") == "FRLG":
                entry["fits"] = "ja"
            else:
                entry["fits"] = "vielleicht"
            if rom_stem and path.stem.lower().startswith(rom_stem.lower()):
                entry["same_name"] = True
        out.append(entry)
    order = {"genau": 0, "ja": 1, "vielleicht": 2, "nein": 3}
    out.sort(key=lambda e: (order[e["fits"]], -e["mtime"]))
    return out
