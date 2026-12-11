"""Maps of a Gen 3 (FireRed-based) ROM: map groups, headers, events, location names, and what happens where.

Everything is found by structure, not by fixed addresses, so repointed hacks work:
- the map group table is a run of pointers whose targets are runs of pointers to map headers
  (header = layout*, events*, scripts*, connections*; layout = width, height and four pointers);
- location names are the longest run of pointers to short strings that the headers' location ids index.

On top of that, ``sources`` answers Ember-style questions with exact places where the ROM says so
(hidden items, event scripts) and marks guesses ("ungefaehr") where a script is only near an event.
"""
from __future__ import annotations

import bisect
import struct
from dataclasses import dataclass, field

from glyphwerk.codec.pcs import decode

try:  # numpy is optional (glyphwerk has no hard dependencies); without it the slower pure-Python scan runs
    import numpy as np
except ImportError:  # pragma: no cover - exercised by the pure-Python test
    np = None

ROM = 0x08000000
HOLES = {0, 0xFFFFFFFF, 0xF7F7F7F7}  # removed maps in a group table
MAPSEC_BASE = 0x58  # FireRed: location ids of Kanto start here; the names table is indexed from it
EXTRA_GROUP = 100   # maps from group tables that the master table does not list get group numbers from here


def _words(rom: bytes):
    a = np.frombuffer(rom[: len(rom) // 4 * 4], dtype="<u4")
    isptr = (a >= ROM) & (a < ROM + len(rom))
    return a, isptr, a.astype(np.int64) - ROM


def _p(rom: bytes, o: int) -> int:
    if o < 0 or o + 4 > len(rom):
        return -1
    v = struct.unpack_from("<I", rom, o)[0]
    return v - ROM if ROM <= v < ROM + len(rom) else -1


def _runs(idx: list[int], min_len: int = 1) -> list[tuple[int, int]]:
    out, start, prev = [], None, None
    for i in idx + [None]:
        if i is not None and prev is not None and i == prev + 1:
            prev = i
            continue
        if start is not None and prev - start + 1 >= min_len:
            out.append((start, prev - start + 1))
        start = prev = i
    return out


@dataclass
class MapInfo:
    group: int
    num: int
    header: int
    layout: int
    events: int
    scripts: int
    width: int
    height: int
    mapsec: int
    music: int
    name: str = ""
    objects: list[dict] = field(default_factory=list)
    warps: list[dict] = field(default_factory=list)
    coords: list[dict] = field(default_factory=list)
    signs: list[dict] = field(default_factory=list)
    map_scripts: list[int] = field(default_factory=list)
    extra: bool = False  # from a group table the master table does not list (number is ours, not the game's)

    @property
    def label(self) -> str:
        return f"{self.name or 'Karte'} ({self.group}.{self.num})"

    def short(self) -> dict:
        return {"group": self.group, "num": self.num, "name": self.name, "label": self.label, "extra": self.extra,
                "header": f"{self.header:07X}", "width": self.width, "height": self.height,
                "mapsec": self.mapsec, "music": self.music, "objects": len(self.objects),
                "warps": len(self.warps), "coords": len(self.coords), "signs": len(self.signs)}


def find_map_table(rom: bytes) -> dict:
    if np is None:
        return _find_map_table_py(rom)
    a, isptr, tgt = _words(rom)
    n = len(a)
    L = np.arange(n - 6)
    lay = (a[L] >= 1) & (a[L] <= 512) & (a[L + 1] >= 1) & (a[L + 1] <= 512) & isptr[L + 2] & isptr[L + 3] \
        & isptr[L + 4] & isptr[L + 5]
    lay_off = np.nonzero(lay)[0].astype(np.int64) * 4
    H = np.arange(n - 7)
    cand = isptr[H] & ((a[H + 1] == 0) | isptr[H + 1]) & ((a[H + 2] == 0) | isptr[H + 2]) & ((a[H + 3] == 0) | isptr[H + 3])
    hdr = np.nonzero(cand & np.isin(tgt[: n - 7], lay_off))[0].astype(np.int64) * 4
    if not len(hdr):
        return {"ok": False, "reason": "keine Kartenkoepfe gefunden"}
    pt_hdr = isptr & np.isin(tgt, hdr)
    # master: a run of pointers whose targets start group tables; hacks blank out removed maps (0), so a
    # group counts when one of its first four slots points to a header
    tw = np.where(isptr & (tgt % 4 == 0), tgt // 4, 0).clip(0, n - 5)
    near = pt_hdr[tw] | pt_hdr[tw + 1] | pt_hdr[tw + 2] | pt_hdr[tw + 3]
    best = None
    for s, c in _runs(np.nonzero(isptr & ~pt_hdr)[0].tolist(), 3):
        good = int(near[s:s + c].sum())
        # trim the run to its longest stretch where at most 1 in 4 entries misses
        if good >= 3 and good >= c * 0.6 and (best is None or good > best[2]):
            best = (s, c, good)
    if not best:
        return {"ok": False, "reason": "keine Kartengruppen-Tabelle gefunden"}
    start, count, _ = best
    return _groups(a, pt_hdr, n, start, count, lambda i: int(tgt[i]))


def _groups(a, pt_hdr, n: int, start: int, count: int, tgt) -> dict:
    groups = [tgt(start + g) for g in range(count)]
    starts = set(groups)
    sizes = []
    for g in groups:
        k, last = 0, 0
        while g // 4 + k < n and (pt_hdr[g // 4 + k] or int(a[g // 4 + k]) in HOLES) and (k == 0 or (g + 4 * k) not in starts) \
                and k < 256:
            if pt_hdr[g // 4 + k]:
                last = k + 1
            k += 1
        sizes.append(last)
    # Header pointers outside these group tables: hacks keep further group tables that the master table
    # does not list (Unbound reaches some maps through its own code). Runs of at least two count.
    known = set()
    for g, s in zip(groups, sizes, strict=True):
        known.update(range(g // 4, g // 4 + s))
    idx = np.nonzero(pt_hdr)[0].tolist() if np is not None and not isinstance(pt_hdr, bytearray) \
        else [i for i, v in enumerate(pt_hdr) if v]
    extra, run = [], []
    for i in idx:
        if i in known:
            continue
        if run and i - run[-1] > 2:  # one hole (0 / FFFFFFFF) may sit between two maps
            extra.append(run)
            run = []
        run.append(i)
    if run:
        extra.append(run)
    extra = [(r[0] * 4, r[-1] - r[0] + 1) for r in extra if len(r) >= 2]
    return {"ok": True, "offset": start * 4, "groups": groups, "sizes": sizes, "extra": extra}


def _py_index(rom: bytes):
    """Pure-Python version of the word scan: words, pointer flags and pointer positions."""
    import sys
    from array import array
    a = array("I")
    a.frombytes(rom[: len(rom) // 4 * 4])
    if sys.byteorder != "little":  # pragma: no cover
        a.byteswap()
    lo, hi = ROM, ROM + len(rom)
    ptr_idx = [i for i, v in enumerate(a) if lo <= v < hi]
    isptr = bytearray(len(a))
    for i in ptr_idx:
        isptr[i] = 1
    return a, isptr, ptr_idx


def _find_map_table_py(rom: bytes) -> dict:
    a, isptr, ptr_idx = _py_index(rom)
    n = len(a)
    lay = set()
    for i in ptr_idx:  # i = L + 2
        L = i - 2
        if L >= 0 and L + 5 < n and 1 <= a[L] <= 512 and 1 <= a[L + 1] <= 512 and isptr[L + 3] and isptr[L + 4] \
                and isptr[L + 5]:
            lay.add(L * 4)
    hdr = set()
    for H in ptr_idx:
        if H + 3 < n and a[H] - ROM in lay and (a[H + 1] == 0 or isptr[H + 1]) and (a[H + 2] == 0 or isptr[H + 2]) \
                and (a[H + 3] == 0 or isptr[H + 3]):
            hdr.add(H * 4)
    if not hdr:
        return {"ok": False, "reason": "keine Kartenkoepfe gefunden"}
    pt_hdr = bytearray(n)
    for i in ptr_idx:
        if a[i] - ROM in hdr:
            pt_hdr[i] = 1

    def near(i):
        t = a[i] - ROM
        if t % 4:
            return False
        w = t // 4
        return any(w + k < n and pt_hdr[w + k] for k in range(4))

    best = None
    for s, c in _runs([i for i in ptr_idx if not pt_hdr[i]], 3):
        good = sum(1 for i in range(s, s + c) if near(i))
        if good >= 3 and good >= c * 0.6 and (best is None or good > best[2]):
            best = (s, c, good)
    if not best:
        return {"ok": False, "reason": "keine Kartengruppen-Tabelle gefunden"}
    return _groups(a, pt_hdr, n, best[0], best[1], lambda i: a[i] - ROM)


def find_location_names(rom: bytes, needed: int) -> dict:
    """Run of pointers to short terminated strings whose length fits the number of location ids."""
    if np is not None:
        _, isptr, tgt = _words(rom)
        ptr_idx = np.nonzero(isptr)[0].tolist()

        def T(i):
            return int(tgt[i])
    else:
        a, _, ptr_idx = _py_index(rom)

        def T(i):
            return a[i] - ROM
    best = None
    for s, n in _runs(ptr_idx, max(needed, 20)):
        ok = 0
        for k in range(n):
            t = T(s + k)
            e = rom.find(b"\xff", t, t + 26)
            ok += e > t + 1
        if ok >= n * 0.95:
            first = T(s)
            sample = rom[first:rom.find(b"\xff", first, first + 26)]
            # the names table has about as many entries as there are location ids; prefer the closest fit
            if any(0xBB <= c <= 0xEE for c in sample) and (best is None or abs(n - needed) < abs(best[1] - needed)):
                best = (s * 4, n)
    if not best:
        return {"ok": False, "names": []}
    o, n = best
    names = []
    for k in range(n):
        t = _p(rom, o + 4 * k)
        names.append(decode(rom[t:rom.find(b"\xff", t, t + 26)]))
    return {"ok": True, "offset": o, "names": names}


def _events(rom: bytes, m: MapInfo) -> None:
    e = m.events
    if e < 0 or e + 20 > len(rom):
        return
    no, nw, nc, nb = rom[e], rom[e + 1], rom[e + 2], rom[e + 3]
    po, pw, pc, pb = (_p(rom, e + 4 + 4 * i) for i in range(4))
    for i in range(no if po >= 0 else 0):
        o = po + 24 * i
        local, gfx = rom[o], rom[o + 1]
        x, y = struct.unpack_from("<hh", rom, o + 4)
        ttype, trange = struct.unpack_from("<HH", rom, o + 12)
        m.objects.append({"id": local, "gfx": gfx, "x": x, "y": y, "trainer": ttype, "sicht": trange,
                          "script": _p(rom, o + 16), "flag": struct.unpack_from("<H", rom, o + 20)[0]})
    for i in range(nw if pw >= 0 else 0):
        o = pw + 8 * i
        x, y = struct.unpack_from("<hh", rom, o)
        m.warps.append({"x": x, "y": y, "ziel_warp": rom[o + 5], "ziel_karte": rom[o + 6], "ziel_gruppe": rom[o + 7]})
    for i in range(nc if pc >= 0 else 0):
        o = pc + 16 * i
        x, y = struct.unpack_from("<hh", rom, o)
        var, val = struct.unpack_from("<HH", rom, o + 6)
        m.coords.append({"x": x, "y": y, "var": var, "wert": val, "script": _p(rom, o + 12)})
    for i in range(nb if pb >= 0 else 0):
        o = pb + 12 * i
        x, y = struct.unpack_from("<hh", rom, o)
        kind = rom[o + 5]
        row = {"x": x, "y": y, "art": kind}
        if kind == 7:  # hidden item
            v = struct.unpack_from("<I", rom, o + 8)[0]
            row.update(item=v & 0xFFFF, flag=(v >> 16) & 0xFF, menge=((v >> 24) & 0x7F) or 1)
        else:
            row["script"] = _p(rom, o + 8)
        m.signs.append(row)
    s = m.scripts
    while s >= 0 and s + 5 <= len(rom) and rom[s] != 0 and len(m.map_scripts) < 16:
        kind, t = rom[s], _p(rom, s + 1)
        if t < 0:
            break
        if kind in (2, 4):  # tables of (var, value, script)
            k = 0
            while t + 8 * k + 8 <= len(rom) and struct.unpack_from("<H", rom, t + 8 * k)[0] and k < 32:
                sp = _p(rom, t + 8 * k + 4)
                if sp >= 0:
                    m.map_scripts.append(sp)
                k += 1
        else:
            m.map_scripts.append(t)
        s += 5


def map_at(rom: bytes, h: int, group: int, num: int, names: list[str] | None = None) -> MapInfo | None:
    """One map from its header offset (None if the header does not look like one)."""
    lay = _p(rom, h)
    if h < 0 or lay < 0 or lay + 8 > len(rom):
        return None
    w, hh = struct.unpack_from("<II", rom, lay)
    music, = struct.unpack_from("<H", rom, h + 16)
    m = MapInfo(group, num, h, lay, _p(rom, h + 4), _p(rom, h + 8), w, hh, rom[h + 20], music)
    _events(rom, m)
    i = m.mapsec - MAPSEC_BASE
    if names and 0 <= i < len(names):
        m.name = names[i]
    return m


def read_maps(rom: bytes) -> dict:
    t = find_map_table(rom)
    if not t["ok"]:
        return t
    maps: list[MapInfo] = []
    for g, (gt, n) in enumerate(zip(t["groups"], t["sizes"], strict=True)):
        for k in range(n):
            m = map_at(rom, _p(rom, gt + 4 * k), g, k)
            if m is not None:
                maps.append(m)
    # further group tables outside the master table: numbered from EXTRA_GROUP on, marked as "extra"
    seen = {m.header for m in maps}
    for j, (gt, n) in enumerate(t.get("extra", [])):
        for k in range(n):
            m = map_at(rom, _p(rom, gt + 4 * k), EXTRA_GROUP + j, k)
            if m is not None and m.header not in seen:
                m.extra = True
                seen.add(m.header)
                maps.append(m)
    secs = [m.mapsec for m in maps if m.mapsec >= MAPSEC_BASE]
    names = find_location_names(rom, (max(secs) - MAPSEC_BASE + 1) if secs else 20)
    for m in maps:
        i = m.mapsec - MAPSEC_BASE
        if names["ok"] and 0 <= i < len(names["names"]):
            m.name = names["names"][i]
    return {"ok": True, "offset": t["offset"], "maps": maps, "names_offset": names.get("offset"),
            "names": names["names"] if names["ok"] else [], "groups": len(t["groups"])}


# ------------------------------------------------------------- what happens where
class Places:
    """Index of every script entry point that a map event or map script names."""

    def __init__(self, maps: list[MapInfo]):
        self.entries: dict[int, tuple[MapInfo, str]] = {}
        for m in maps:
            self._add(m)
        self.sorted = sorted(self.entries)

    def add(self, m: MapInfo) -> None:
        """Add a map found later (the live trace meets maps outside the group table)."""
        self._add(m)
        self.sorted = sorted(self.entries)

    def _add(self, m: MapInfo) -> None:
        for o in m.objects:
            if o["script"] >= 0:
                self.entries.setdefault(o["script"], (m, f"Figur {o['id']} ({o['x']},{o['y']})"))
        for c in m.coords:
            if c["script"] >= 0:
                self.entries.setdefault(c["script"], (m, f"Feld ({c['x']},{c['y']})"))
        for s in m.signs:
            if s.get("script", -1) >= 0:
                self.entries.setdefault(s["script"], (m, f"Schild ({s['x']},{s['y']})"))
        for sp in m.map_scripts:
            self.entries.setdefault(sp, (m, "Kartenskript"))

    def where(self, adr: int, near: int = 0x200) -> dict | None:
        i = bisect.bisect_right(self.sorted, adr) - 1
        if i < 0:
            return None
        start = self.sorted[i]
        if adr - start > near:
            return None
        m, what = self.entries[start]
        return {"karte": m.label, "group": m.group, "num": m.num, "wo": what,
                "sicher": adr - start <= 16, "script": f"{start:07X}"}


def _find_all(rom: bytes, pat: bytes) -> list[int]:
    out, i = [], rom.find(pat)
    while i >= 0:
        out.append(i)
        i = rom.find(pat, i + 1)
    return out


def item_sources(rom: bytes, maps: list[MapInfo], places: Places | None = None) -> dict[int, list[dict]]:
    """item id -> places: hidden items (exact), item balls and gifts (setorcopyvar 0x8000/0x8001 + callstd)."""
    places = places or Places(maps)
    out: dict[int, list[dict]] = {}
    for m in maps:
        for s in m.signs:
            if s.get("art") == 7 and s.get("item"):
                out.setdefault(s["item"], []).append({"art": "versteckt", "karte": m.label, "group": m.group,
                                                      "num": m.num, "wo": f"({s['x']},{s['y']})",
                                                      "menge": s["menge"], "sicher": True})
    for i in _find_all(rom, b"\x1a\x00\x80"):
        if rom[i + 5:i + 8] != b"\x1a\x01\x80" or rom[i + 10] != 0x09:
            continue
        item = struct.unpack_from("<H", rom, i + 3)[0]
        qty = struct.unpack_from("<H", rom, i + 8)[0]
        if not item or item > 2000 or qty > 999:
            continue
        w = places.where(i)
        art = "Fund" if rom[i + 11] == 1 else "Geschenk"
        row = {"art": art, "menge": qty, "adr": f"{i:07X}"}
        if w:
            row.update(w)
            row["sicher"] = w["sicher"]
        else:
            row.update(karte="", sicher=False)
        out.setdefault(item, []).append(row)
    return out


def script_refs(rom: bytes, places: Places, opcode: int, target: int) -> list[dict]:
    """Places whose scripts run ``opcode <pointer to target>`` (e.g. 0x86 pokemart)."""
    pat = bytes([opcode]) + struct.pack("<I", target + ROM)
    res = []
    for i in _find_all(rom, pat):
        w = places.where(i)
        res.append(w or {"karte": "", "sicher": False, "adr": f"{i:07X}"})
    return res


def trainer_places(rom: bytes, places: Places) -> dict[int, list[dict]]:
    """trainer id -> places (trainerbattle 0x5C, any type)."""
    out: dict[int, list[dict]] = {}
    for i in _find_all(rom, b"\x5c"):
        if i + 4 > len(rom) or rom[i + 1] > 15:  # CFRU adds battle types (e.g. 13 = rematch-free single)
            continue
        tid = struct.unpack_from("<H", rom, i + 2)[0]
        if not 0 < tid < 1000:
            continue
        w = places.where(i, near=0x40)
        if w and w["sicher"]:
            out.setdefault(tid, []).append(w)
    return out
