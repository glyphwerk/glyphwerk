"""Texts, trainers and graphics of a ROM, for the translation side of the studio.

* Texts: every string some pointer points at (the same method Ember Studio and our pipeline use), decoded,
  measured with the game font, and paired with the same pointer slot in a second language profile of the hack
  (for example the English original) - so every text shows its source.
* Trainers: the trainer table (FireRed layout, 40 bytes) found at its home address or by its shape, with class
  names and the team's species.
* Graphics: every LZ77 block that decodes to whole 4bpp tiles, drawn with a chosen palette.
"""

from __future__ import annotations

import struct

from glyphwerk.codec.pcs import decode
from glyphwerk.desk.tables import name_table, ptr

LETTERS = set(range(0xBB, 0xEF)) | set(range(0x01, 0x1F)) | {0x1A, 0x1B} | set(range(0xF1, 0xF7))
TEXTISH = LETTERS | set(range(0xA1, 0xBB)) | {0x00, 0x2D, 0x34, 0x35, 0x36, 0x51, 0x52, 0x53, 0x54, 0x5A, 0x5B,
                                               0x5C, 0x5D, 0x68, 0x6F, 0xB0, 0xB1, 0xB2, 0xB3, 0xB4, 0xB5, 0xB6, 0xF0}
FC_ARGS = {0x01: 1, 0x02: 1, 0x03: 1, 0x04: 3, 0x05: 1, 0x06: 1, 0x07: 0, 0x08: 1, 0x09: 0, 0x0A: 0, 0x0B: 2,
           0x0C: 1, 0x0D: 1, 0x0E: 1, 0x0F: 0, 0x10: 2, 0x11: 1, 0x12: 1, 0x13: 1, 0x14: 1, 0x15: 0, 0x16: 0,
           0x17: 0, 0x18: 0}


def string_end(rom: bytes, t: int, maxlen: int = 1200) -> int:
    """End (index of 0xFF) of a plausible text at t, or -1."""
    if t <= 0 or t >= len(rom):
        return -1
    if rom[t - 1] not in (0xFF, 0x00) and t % 4:
        return -1
    i, letters, chars = t, 0, 0
    lim = min(len(rom), t + maxlen)
    while i < lim:
        b = rom[i]
        if b == 0xFF:
            break
        if b == 0xFC:
            a = rom[i + 1] if i + 1 < lim else 0
            i += 2 + FC_ARGS.get(a, 0)
            continue
        if b == 0xFD:
            i += 2
            continue
        if b in (0xF8, 0xF9):
            i += 2
            continue
        if b in (0xFA, 0xFB, 0xFE):
            i += 1
            continue
        if b not in TEXTISH:
            return -1
        chars += 1
        if b in LETTERS:
            letters += 1
        i += 1
    if i >= lim or chars < 2 or letters < 2 or letters < 0.5 * chars:
        return -1
    if t >= 1 and rom[t - 1] == 0x00 and t >= 2 and rom[t - 2] in LETTERS:
        return -1  # starts after a space inside another text: a fragment
    return i


# Script commands carry their text pointer as an unaligned argument, so a scan of aligned words misses those texts
# (about a third of all dialogue in a FireRed hack): loadword 0/1 <text> (msgbox), message <text>, and the texts of
# trainerbattle (intro, defeat and, for some types, a third one).
_SCRIPT_TEXT_ARGS = ((b"\x0f\x00", 2), (b"\x0f\x01", 2), (b"\x67", 1))
_TRAINERBATTLE = b"\x5c"


def _rom_ptr_at(rom: bytes, j: int) -> int:
    if j + 4 > len(rom) or rom[j + 3] not in (0x08, 0x09):
        return -1
    v = int.from_bytes(rom[j:j + 4], "little") - 0x08000000
    return v if 0 <= v < len(rom) else -1


def script_text_slots(rom: bytes) -> dict[int, list[int]]:
    """target -> unaligned slots of script commands that take a text (see ``_SCRIPT_TEXT_ARGS``)."""
    out: dict[int, list[int]] = {}
    for op, arg in _SCRIPT_TEXT_ARGS:
        i = rom.find(op)
        while i >= 0:
            v = _rom_ptr_at(rom, i + arg)
            if v >= 0:
                out.setdefault(v, []).append(i + arg)
            i = rom.find(op, i + 1)
    i = rom.find(_TRAINERBATTLE)
    while i >= 0:
        if i + 18 <= len(rom) and rom[i + 1] <= 15:   # type; CFRU adds a few battle types
            for k in (6, 10, 14):                     # 5C type trainer(2) local(2) then up to three pointers
                v = _rom_ptr_at(rom, i + k)
                if v >= 0:
                    out.setdefault(v, []).append(i + k)
        i = rom.find(_TRAINERBATTLE, i + 1)
    return out


def scan_texts(rom: bytes) -> list[dict]:
    """[{adr, ende, zeiger: [slot offsets]}] for every pointed-at text, sorted by address.

    Pointers are aligned words (tables, code) and the unaligned text arguments of script commands
    (:func:`script_text_slots`); either way the target must look like a text (:func:`string_end`).
    """
    try:
        import numpy as np
    except ImportError:  # pragma: no cover - slow path without numpy
        np = None
    targets: dict[int, list[int]] = {}
    n = len(rom) // 4 * 4
    if np is not None:
        a = np.frombuffer(rom[:n], dtype="<u4")
        m = (a >= 0x08000000) & (a < 0x08000000 + len(rom))
        idx = np.nonzero(m)[0]
        for slot, v in zip((idx * 4).tolist(), (a[idx] - 0x08000000).tolist(), strict=True):
            targets.setdefault(v, []).append(slot)
    else:
        for slot in range(0, n, 4):
            v = struct.unpack_from("<I", rom, slot)[0]
            if 0x08000000 <= v < 0x08000000 + len(rom):
                targets.setdefault(v - 0x08000000, []).append(slot)
    for v, slots in script_text_slots(rom).items():
        targets[v] = slots + targets.get(v, [])   # script slots first: they say where a text is shown
    out = []
    for t in sorted(targets):
        e = string_end(rom, t)
        if e > 0:
            out.append({"adr": t, "ende": e, "zeiger": targets[t][:8], "n_zeiger": len(targets[t])})
    return out


def pair(texts: list[dict], other: bytes) -> dict[int, int]:
    """adr -> address of the text the same pointer slot points at in the other ROM."""
    out = {}
    for t in texts:
        for slot in t["zeiger"]:
            q = ptr(other, slot)
            if q >= 0 and string_end(other, q) > 0:
                out[t["adr"]] = q
                break
    return out


def text_of(rom: bytes, adr: int, end: int | None = None) -> tuple[str, bytes]:
    if end is None:
        end = rom.find(b"\xff", adr, adr + 1200)
    raw = rom[adr:end]
    return decode(raw), raw


# ---------------------------------------------------------------- trainers
TRAINERS_FR = 0x23EAC8
CLASSES_FR = 0x23E558


def _trainers_ok(rom: bytes, o: int, k: int = 30) -> bool:
    for i in range(1, k + 1):
        e = o + i * 40
        if e + 40 > len(rom) or not 1 <= rom[e + 32] <= 6 or ptr(rom, e + 36) < 0:
            return False
    return True


def find_trainers(rom: bytes) -> dict:
    o = TRAINERS_FR if _trainers_ok(rom, TRAINERS_FR) else -1
    if o < 0:
        return {"ok": False, "why": "Trainertabelle nicht an der FireRed-Adresse"}
    n = 1
    while n < 10000 and o + (n + 1) * 40 <= len(rom) and 1 <= rom[o + n * 40 + 32] <= 6 and ptr(rom, o + n * 40 + 36) >= 0:
        n += 1
    classes = []
    # empty entries inside the table are normal (unused class slots); only a slot without 0xFF ends it
    used = max(rom[o + i * 40 + 1] for i in range(n))
    for i in range(max(255, used + 1)):
        c = CLASSES_FR + i * 13
        end = rom.find(b"\xff", c, c + 13)
        if end < 0:
            if i > used:
                break
            end = c + 13  # a name that fills its slot (no terminator) still names a class in use
        classes.append(decode(rom[c:end]))
    return {"ok": True, "offset": o, "count": n, "classes": classes}


def read_trainers(rom: bytes, table: dict) -> list[dict]:
    species = name_table(rom, "species_names", 11)
    sp = species.get("names", [])
    out = []
    for i in range(table["count"]):
        e = table["offset"] + i * 40
        flags, cls, mus, pic = rom[e:e + 4]
        end = rom.find(b"\xff", e + 4, e + 16)
        name = decode(rom[e + 4:end if end >= 0 else e + 16])
        size, party = rom[e + 32], ptr(rom, e + 36)
        stride = 16 if flags & 1 else 8
        team = []
        if party >= 0:
            for k in range(size):
                m = party + k * stride
                lvl, spc = struct.unpack_from("<HH", rom, m + 2)
                team.append({"species": spc, "name": sp[spc] if spc < len(sp) else str(spc), "level": lvl})
        out.append({"id": i, "name": name, "class": cls,
                    "class_name": table["classes"][cls] if cls < len(table["classes"]) else str(cls),
                    "female": bool(mus & 0x80), "pic": pic, "double": bool(struct.unpack_from("<I", rom, e + 24)[0]),
                    "team": team, "offset": e})
    return out


# ---------------------------------------------------------------- graphics
def _lz_head(rom: bytes, ptr: int, size: int) -> bool:
    o = ptr - 0x08000000
    # hacks sometimes pack a little more than one picture (0x820 instead of 0x800); the first part is drawn
    return 0 <= o < len(rom) - 4 and rom[o] == 0x10 and size <= int.from_bytes(rom[o + 1:o + 4], "little") <= 4 * size


def _tagged_run(rom: bytes, start: int, size_field: bool, data_size: int) -> int:
    """Length of a run of 8-byte entries {LZ pointer, [u16 size,] u16 tag = index} from ``start``.

    After the first 8 entries a smaller tag is accepted too: expanded tables fill unused slots with a
    placeholder (Unbound repeats entry 201 between the old and the new species)."""
    n = 0
    while start + 8 * n + 8 <= len(rom):
        e = start + 8 * n
        ptr = struct.unpack_from("<I", rom, e)[0]
        if size_field:
            size, tag = struct.unpack_from("<HH", rom, e + 4)
            ok = data_size <= size <= 4 * data_size  # CFRU: some sheets say 0x1000
        else:
            tag, pad = struct.unpack_from("<HH", rom, e + 4)
            ok = pad == 0
        ok = ok and (tag == n or (n >= 8 and tag < n))
        if not ok or not _lz_head(rom, ptr, data_size):
            break
        n += 1
    return n


def sprite_tables(rom: bytes) -> dict:
    """All runs of Gen 3 sprite tables, found by shape: ``{data*, u16 0x800, u16 tag}`` (64x64 pictures)
    and ``{palette*, u16 tag, u16 0}`` (palettes), tag = index. Returns ``{"pics": [(off, n)], "pals": [...]}``.

    Pokemon front pictures, trainer pictures and their palettes all have this shape; which is which follows
    from the lengths (see :func:`pick_tables`), so expanded tables of hacks are found as well."""
    import re
    runs: dict = {"pics": [], "pals": []}
    pat = b"\x00\x08\x00\x00"  # size 0x800, tag 0
    i = rom.find(pat)
    while i >= 0:
        s = i - 4
        if s % 4 == 0:
            n = _tagged_run(rom, s, True, 0x800)
            if n >= 8:
                runs["pics"].append((s, n))
        i = rom.find(pat, i + 1)
    for mt in re.finditer(rb"[\x08\x09]\x00\x00\x00\x00...[\x08\x09]\x01\x00\x00\x00", rom, re.S):
        s = mt.start() - 3
        if s % 4 == 0:
            n = _tagged_run(rom, s, False, 0x20)
            if n >= 8:
                runs["pals"].append((s, n))
    return runs


def pick_tables(runs: dict, needed: int, longest: bool = False) -> dict:
    """Picture and palette table: the longest run (Pokemon) or, for trainers, the shortest run that still
    has ``needed`` entries and is not the longest one."""
    out = {}
    for k in ("pics", "pals"):
        rs = sorted(runs[k], key=lambda r: r[1])
        if not rs:
            return {"ok": False, "why": "keine Bildtabelle gefunden"}
        if longest:
            out[k] = rs[-1]
            continue
        cand = [r for r in rs[:-1] if r[1] >= needed] or [r for r in rs if r[1] >= needed]
        if not cand:
            return {"ok": False, "why": f"keine Bildtabelle mit {needed} Einträgen"}
        out[k] = cand[0]
    return {"ok": True, "pics": out["pics"][0], "pals": out["pals"][0], "count": min(out["pics"][1], out["pals"][1])}


def pic_png(rom: bytes, table: dict, index: int) -> tuple[int, int, bytes]:
    """RGBA of one 64x64 picture of a table from :func:`pick_tables` (colour 0 transparent)."""
    from glyphwerk.gfx.lz77 import decompress_lz77
    if not table.get("ok") or not 0 <= index < table["count"]:
        raise ValueError("kein solches Bild")
    p = struct.unpack_from("<I", rom, table["pics"] + 8 * index)[0] - 0x08000000
    q = struct.unpack_from("<I", rom, table["pals"] + 8 * index)[0] - 0x08000000
    data, _ = decompress_lz77(rom, p)
    return render_tiles(data[:0x800], 8, palette_at(rom, q))


def scan_lz(rom: bytes, limit: int = 20000) -> list[dict]:
    from glyphwerk.gfx.lz77 import decompress_lz77
    out = []
    o = 0
    while o < len(rom) - 4 and len(out) < limit:
        o = rom.find(b"\x10", o)
        if o < 0:
            break
        if o % 4 == 0:
            size = int.from_bytes(rom[o + 1:o + 4], "little")
            if 64 <= size <= 0x40000 and size % 32 == 0 and (rom[o + 4] & 0x80) == 0:
                try:
                    data, used = decompress_lz77(rom, o)
                    if len(data) == size:
                        out.append({"offset": o, "size": size, "packed": used, "tiles": size // 32})
                        o += max(4, used // 4 * 4)
                        continue
                except Exception:
                    pass
        o += 1
    return out


def palette_at(rom: bytes, off: int) -> list[tuple[int, int, int]]:
    from glyphwerk.gfx.lz77 import decompress_lz77
    raw = rom[off:off + 32]
    if rom[off] == 0x10 and int.from_bytes(rom[off + 1:off + 4], "little") in (0x20, 0x40, 0x200):
        raw = decompress_lz77(rom, off)[0][:32]
    out = []
    for i in range(16):
        c = struct.unpack_from("<H", raw, i * 2)[0]
        out.append(((c & 31) << 3, ((c >> 5) & 31) << 3, ((c >> 10) & 31) << 3))
    return out


GREY = [(int(255 - i * 17), int(255 - i * 17), int(255 - i * 17)) for i in range(16)]


def render_tiles(data: bytes, width_tiles: int, pal: list | None = None) -> tuple[int, int, bytes]:
    pal = pal or GREY
    n = len(data) // 32
    w = max(1, min(width_tiles, n))
    h = (n + w - 1) // w
    W, H = w * 8, h * 8
    out = bytearray(W * H * 4)
    for t in range(n):
        tx, ty = t % w, t // w
        for y in range(8):
            for x in range(8):
                b = data[t * 32 + y * 4 + x // 2]
                v = (b >> 4) if x & 1 else (b & 15)
                p = ((ty * 8 + y) * W + tx * 8 + x) * 4
                out[p:p + 4] = bytes((*pal[v], 0 if v == 0 and pal is not GREY else 255))
    return W, H, bytes(out)
