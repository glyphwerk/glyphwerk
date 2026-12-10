"""The game's own tables, found from the ROM and checked by their shape.

Gen-3 games keep a header at 0x100 with pointers to the main tables (species names 0x144, move names 0x148,
ability names 0x1C0, items 0x1C8, ...). Hacks built with binary tools and engine upgrades like CFRU repoint the
tables and update the header, so it is the best first guess; every table is still checked by its shape before
anything is read from it.

Items (FireRed layout, 44 bytes): name[14], u16 id, u16 price, u8 hold effect, u8 param, ptr description,
u8 importance, u8 -, u8 pocket, u8 type, ptr field use, u8 battle usage, ptr battle use, u8 secondary id.
Shops: the ``pokemart`` script command (0x86) followed by a pointer to a 0-terminated list of u16 item ids.
"""

from __future__ import annotations

import struct

from glyphwerk.codec.pcs import decode, encode

HDR = {"species_names": 0x144, "move_names": 0x148, "ability_names": 0x1C0, "items": 0x1C8, "moves": 0x1CC}
POCKETS = {1: "Items", 2: "Basis-Items", 3: "Bälle", 4: "TM/VM", 5: "Beeren"}


def ptr(rom: bytes, off: int) -> int:
    """ROM offset a pointer at ``off`` points to, or -1."""
    if off < 0 or off + 4 > len(rom):
        return -1
    v = struct.unpack_from("<I", rom, off)[0]
    if 0x08000000 <= v < 0x08000000 + len(rom):
        return v - 0x08000000
    return -1


def _name_ok(rom: bytes, o: int, stride: int, k: int) -> bool:
    end = rom.find(b"\xff", o, o + stride)
    if end < 0:
        return False
    return k == 0 or (end > o and any(rom[o:end]))


def _name_at(rom: bytes, o: int, maxlen: int) -> str:
    end = rom.find(b"\xff", o, o + maxlen)
    return decode(rom[o:end if end >= 0 else o + maxlen])


def string_at(rom: bytes, off: int, maxlen: int = 400) -> str:
    if off < 0:
        return ""
    end = rom.find(b"\xff", off, off + maxlen)
    return decode(rom[off:end if end >= 0 else off + maxlen])


def name_table(rom: bytes, key: str, stride: int, limit: int = 3000) -> dict:
    o = ptr(rom, HDR[key])
    if o < 0:
        return {"ok": False, "why": "Header-Zeiger fehlt"}

    def run(s):
        k = 0
        while k < limit and o + (k + 1) * s <= len(rom) and _name_ok(rom, o + k * s, s, k):
            k += 1
        return k
    # engine upgrades widen name fields (CFRU: abilities 17 bytes); take the stride that reads the longest run
    n, stride = max((run(s), s) for s in dict.fromkeys((stride, 17, 13, 11, 14, 12)))
    if n < 20:
        return {"ok": False, "why": f"nur {n} Namen in Folge"}
    return {"ok": True, "offset": o, "stride": stride, "count": n,
            "names": [_name_at(rom, o + i * stride, stride) for i in range(n)]}


def find_items(rom: bytes) -> dict:
    o = ptr(rom, HDR["items"])
    if o < 0:
        return {"ok": False, "why": "Header-Zeiger 0x1C8 fehlt"}
    best = None
    for s in range(40, 100, 4):
        good = sum(1 for k in range(1, 41)
                   if o + s * k + 16 <= len(rom) and _name_ok(rom, o + s * k, 14, k)
                   and struct.unpack_from("<H", rom, o + s * k + 14)[0] == k)
        if good >= 30 and (best is None or good > best[1]):
            best = (s, good)
    if not best:
        return {"ok": False, "why": "Item-Einträge haben ein unbekanntes Format"}
    s = best[0]
    last, n, miss = 0, 1, 0
    while n < 5000 and o + (n + 1) * s <= len(rom) and miss < 64:
        e = o + n * s
        # an entry counts when it has a name or carries its own index (hacks leave unnamed slots between items)
        if _name_ok(rom, e, 14, n) or struct.unpack_from("<H", rom, e + 14)[0] == n:
            last, miss = n, 0
        elif any(rom[e:e + s]):
            miss += 1
        n += 1
    return {"ok": True, "offset": o, "stride": s, "count": last + 1, "vanilla": s == 44}


def read_items(rom: bytes, table: dict) -> list[dict]:
    o, s = table["offset"], table["stride"]
    out = []
    for i in range(table["count"]):
        e = o + i * s
        if not any(rom[e:e + s]):
            continue
        item_id, price = struct.unpack_from("<HH", rom, e + 14)
        np_ = long_name_ptr(rom, e)
        name = string_at(rom, np_, 40) if np_ >= 0 else _name_at(rom, e, 14)
        row = {"index": i, "id": item_id, "name": name, "price": price, "offset": e,
               "name_zeiger": f"{np_:07X}" if np_ >= 0 else "",
               "hold_effect": rom[e + 18], "param": rom[e + 19]}
        if s >= 44:
            row["description"] = string_at(rom, ptr(rom, e + 20), 200)
            row["pocket"] = POCKETS.get(rom[e + 26], str(rom[e + 26]))
            row["importance"] = rom[e + 24]
        out.append(row)
    return out


def long_name_ptr(rom: bytes, e: int) -> int:
    """Engine upgrades (CFRU) keep names longer than the field elsewhere: the field then starts with a pointer
    to the real name. -> ROM offset of that name, or -1 when the field holds the name itself."""
    p = ptr(rom, e)
    if p < 0 or e + 4 > len(rom):
        return -1
    end = rom.find(b"\xff", p, p + 40)
    return p if end > p else -1


def encode_name(text: str, maxlen: int = 14) -> bytes:
    raw, bad = encode(text, terminate=True)
    if bad:
        raise ValueError(f"nicht darstellbar: {''.join(bad)}")
    if len(raw) > maxlen:
        raise ValueError(f"zu lang: {len(raw) - 1} von {maxlen - 1} Zeichen")
    return raw + b"\xff" * (maxlen - len(raw))  # pad like the game does


def item_edit_bytes(rom: bytes, table: dict, index: int, field: str, value) -> tuple[int, bytes]:
    """(offset, new bytes) for one item field. Fields: name, price."""
    if not 0 <= index < table["count"]:
        raise ValueError("kein solches Item")
    e = table["offset"] + index * table["stride"]
    if field == "price":
        v = int(value)
        if not 0 <= v <= 0xFFFF:
            raise ValueError("Preis 0 bis 65535")
        return e + 16, struct.pack("<H", v)
    if field == "name":
        if long_name_ptr(rom, e) >= 0:
            raise ValueError("dieser Name steht per Zeiger an anderer Stelle (langer Name); "
                             "Bearbeiten kommt mit dem Bau-Schritt, der Texte verschieben kann")
        return e, encode_name(str(value), 14)
    raise ValueError(f"Feld {field} ist nicht bearbeitbar")


def find_shops(rom: bytes, item_count: int, names: list[str] | None = None, limit: int = 600) -> list[dict]:
    """Every ``pokemart`` command (0x86 + pointer) whose list is 1-64 valid item ids ending with 0x0000."""
    out, seen = [], set()
    pos = rom.find(b"\x86", 0)
    while pos >= 0 and len(out) < limit:
        t = ptr(rom, pos + 1)
        if t >= 0 and t % 2 == 0 and t not in seen:
            ids, k = [], t
            while k + 2 <= len(rom) and len(ids) <= 64:
                v = struct.unpack_from("<H", rom, k)[0]
                if v == 0:
                    break
                ids.append(v)
                k += 2
            if 1 <= len(ids) <= 64 and all(0 < v < item_count for v in ids) and len(set(ids)) == len(ids):
                # a real script command sits between other script bytes; a list made of one repeated value is not a shop
                seen.add(t)
                out.append({"command": pos, "list": t, "items": ids,
                            "names": [names[v] if names and v < len(names) else str(v) for v in ids]})
        pos = rom.find(b"\x86", pos + 1)
    return out


def shop_edit_bytes(shop: dict, ids: list[int]) -> tuple[int, bytes]:
    """New list in place: never longer than the old one (the rest becomes 0x0000)."""
    if len(ids) > len(shop["items"]):
        raise ValueError("ein Laden kann an seinem Platz nicht wachsen (Verschieben kommt mit dem Bau-Schritt)")
    data = b"".join(struct.pack("<H", v) for v in ids) + b"\x00\x00" * (len(shop["items"]) - len(ids) + 1)
    return shop["list"], data


def find_item_icons(rom: bytes, count: int) -> int:
    """Offset of the item icon table: ``count`` pairs (picture, palette), both LZ77, 24x24 4bpp and 16 colours."""
    def lz(o, size):
        return 0 <= o < len(rom) - 4 and rom[o] == 0x10 and int.from_bytes(rom[o + 1:o + 4], "little") == size
    best = -1
    for o in range(0, len(rom) - 16, 4):
        if rom[o + 3] not in (0x08, 0x09):
            continue
        p, q = ptr(rom, o), ptr(rom, o + 4)
        if not (lz(p, 0x120) and lz(q, 0x20)):
            continue
        n = 0
        while n < count and lz(ptr(rom, o + n * 8), 0x120) and lz(ptr(rom, o + n * 8 + 4), 0x20):
            n += 1
        if n >= min(count, 100) * 0.9:
            return o
        if n > 40 and best < 0:
            best = o
    return best


def item_icon_rgba(rom: bytes, icons: int, index: int) -> bytes | None:
    """24x24 RGBA of one item icon (colour 0 transparent)."""
    from glyphwerk.gfx.lz77 import decompress_lz77
    if icons < 0:
        return None
    p, q = ptr(rom, icons + index * 8), ptr(rom, icons + index * 8 + 4)
    if p < 0 or q < 0:
        return None
    try:
        tiles, _ = decompress_lz77(rom, p)
        pal_raw, _ = decompress_lz77(rom, q)
    except Exception:
        return None
    pal = []
    for i in range(16):
        c = struct.unpack_from("<H", pal_raw, i * 2)[0]
        pal.append(((c & 31) << 3, ((c >> 5) & 31) << 3, ((c >> 10) & 31) << 3))
    out = bytearray(24 * 24 * 4)
    for t in range(9):
        tx, ty = t % 3, t // 3
        for y in range(8):
            for x in range(8):
                b = tiles[t * 32 + y * 4 + x // 2]
                v = (b >> 4) if x & 1 else (b & 15)
                px = ((ty * 8 + y) * 24 + tx * 8 + x) * 4
                if v:
                    out[px:px + 4] = bytes((*pal[v], 255))
    return bytes(out)
