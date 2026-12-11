"""Live trace: while you play, show where in the ROM the game is right now.

Every frame a small hook reads the game's script contexts. When a script starts (talking to someone,
reading a sign, stepping on a trigger) or a message is loaded, the trace records the ROM address and
maps it back to what the Studio already knows: the map and event the script belongs to, and the text.

Nothing is read from fixed addresses of one game. The two script contexts are found by their shape
(command table and table end are ROM pointers a few hundred bytes apart, depth <= 20, mode <= 2), the
active map by comparing the game's copy of the map header with the headers found in the ROM.

Layout of a Gen 3 script context (pokeemerald/pokefirered ``struct ScriptContext``):
  +0 stackDepth u8, +1 mode u8, +4 nativePtr, +8 scriptPtr, +0x0C stack[20], +0x5C cmdTable,
  +0x60 cmdTableEnd, +0x64 data[4]. ``msgbox`` is ``loadword 0, text`` so data[0] holds the text.
"""
from __future__ import annotations

import struct
import threading
from collections import deque

ROM = 0x08000000
EWRAM = 0x02000000
IWRAM = 0x03000000
CTX_SIZE = 0x74
SAVE_BLOCK1_PTR = 0x03005008  # FireRed and CFRU hacks (player position, flags, vars)
FLAGS_OFF, FLAGS_LEN = 0xEE0, 0x120   # FireRed SaveBlock1: 0x900 flags
VARS_OFF, VARS_LEN = 0x1000, 0x200    # FireRed SaveBlock1: vars 0x4000-0x40FF
BADGE_FLAG = 0x820                    # FireRed FLAG_BADGE01_GET; badges 1-8 follow
TEMP_FLAGS = 0x20                    # flags 0x00-0x1F are cleared on every map load
TEMP_VARS = 0x10                      # vars 0x4000-0x400F are scratch space


OTHER_LAYOUT = (b"BPE", b"AXV", b"AXP")  # Emerald, Ruby, Sapphire: flags and vars live elsewhere


def save_block1(emu) -> int | None:
    p = struct.unpack("<I", emu.read(SAVE_BLOCK1_PTR, 4))[0]
    return p if EWRAM <= p < EWRAM + 0x40000 - VARS_OFF - VARS_LEN else None


def read_flags(emu) -> bytes | None:
    p = save_block1(emu)
    return emu.read(p + FLAGS_OFF, FLAGS_LEN) if p else None


def set_flag(emu, flag: int, on: bool) -> None:
    p = save_block1(emu)
    if p is None or not 0 <= flag < FLAGS_LEN * 8:
        raise ValueError("Flag außerhalb des Bereichs oder Spiel noch nicht geladen")
    a = p + FLAGS_OFF + flag // 8
    b = emu.read(a, 1)[0]
    b = b | (1 << (flag % 8)) if on else b & ~(1 << (flag % 8))
    emu.write(a, bytes([b]))


def diff_flags(old: bytes, new: bytes) -> list[tuple[int, bool]]:
    out = []
    for i, (a, b) in enumerate(zip(old, new, strict=True)):
        if a != b:
            for bit in range(8):
                if (a ^ b) >> bit & 1 and i * 8 + bit >= TEMP_FLAGS:
                    out.append((i * 8 + bit, bool(b >> bit & 1)))
    return out


def diff_vars(old: bytes, new: bytes) -> list[tuple[int, int, int]]:
    out = []
    for i in range(TEMP_VARS, len(new) // 2):
        a, b = struct.unpack_from("<H", old, 2 * i)[0], struct.unpack_from("<H", new, 2 * i)[0]
        if a != b:
            out.append((0x4000 + i, a, b))
    return out


def _rom_ptr(v: int, rom_len: int) -> bool:
    return ROM <= v < ROM + rom_len


def find_script_contexts(iwram: bytes, ewram: bytes, rom_len: int) -> list[int]:
    """Addresses of struct ScriptContext candidates (normally exactly two, both sharing one command table)."""
    found: list[tuple[int, int]] = []
    for base, buf in ((IWRAM, iwram), (EWRAM, ewram)):
        for off in range(0, len(buf) - CTX_SIZE, 4):
            t, e = struct.unpack_from("<II", buf, off + 0x5C)
            if not (_rom_ptr(t, rom_len) and _rom_ptr(e - 1, rom_len)):
                continue
            n = e - t
            if n % 4 or not 0x100 <= n <= 0x1000:
                continue
            if buf[off] > 20 or buf[off + 1] > 2:
                continue
            sp = struct.unpack_from("<I", buf, off + 8)[0]
            if sp and not _rom_ptr(sp, rom_len):
                continue
            found.append((base + off, t))
    if not found:
        return []
    # keep the command table most candidates agree on (the real contexts share it)
    tables: dict[int, int] = {}
    for _, t in found:
        tables[t] = tables.get(t, 0) + 1
    best = max(tables, key=tables.get)
    return [a for a, t in found if t == best][:4]


def find_map_header_copy(ewram: bytes, keys: dict[tuple[int, int, int], object]) -> int | None:
    """EWRAM address of the game's copy of the current map header (layout*, events*, scripts*)."""
    for off in range(0, len(ewram) - 12, 4):
        k = struct.unpack_from("<III", ewram, off)
        if k in keys:
            return EWRAM + off
    return None


class Trace:
    """Collects what the game does; ``hook`` runs inside the emulator thread after every frame."""

    def __init__(self, rom: bytes, maps: list, places, text_starts: set[int], decode_text, names: list | None = None):
        self.rom = rom
        self.places = places
        self.names = names or []
        self.extra: list = []  # maps the group table did not list, met while playing
        self._tcache: dict = {}
        self.cur_ort: dict | None = None
        self._flags: bytes | None = None
        self._vars: bytes | None = None
        self._script_frame = -10**9
        self._noisy: set = set()
        self._idle: bytes | None = None
        self._scene: int | None = None
        self.scenes: dict[int, bytes] = {}  # number of a script event -> state taken just before it
        self.text_starts = text_starts
        self.decode_text = decode_text
        self.keys = {(m.layout + ROM, m.events + ROM if m.events >= 0 else 0, m.scripts + ROM if m.scripts >= 0 else 0): m
                     for m in maps if m.layout >= 0}
        self.ctx: list[int] = []
        self.header_addr: int | None = None
        self.last_ptr: dict[int, int] = {}
        self.last_text = 0
        self.last_map = None
        self.history: deque = deque(maxlen=80)
        self.lock = threading.Lock()
        self.seq = 0
        self.frame = 0
        self.note = ""

    # ---------- detection (needs a game that is past the title screen) ----------
    def detect(self, emu) -> bool:
        with emu.lock:
            iw = bytes(emu.block("iwram")[0])
            ew = bytes(emu.block("wram")[0])
        self.ctx = find_script_contexts(iw, ew, len(self.rom))
        self.header_addr = find_map_header_copy(ew, self.keys)
        if self.header_addr is None:  # current map is outside the group table: take the header by shape
            try:
                from glyphwerk.bot.live import MemoryDump, find_header
                a, _ = find_header(MemoryDump(self.rom, ew, iw))
                self.header_addr = a if a < IWRAM else None
            except Exception:
                self.header_addr = None
        if not self.ctx:
            self.note = "Skript-Kontexte noch nicht gefunden (Titelbild?)"
        elif self.header_addr is None:
            self.note = "Karte noch nicht gefunden (Titelbild?)"
        else:
            self.note = ""
        return bool(self.ctx) and self.header_addr is not None

    # ---------- per frame ----------
    def hook(self, emu) -> None:
        self.frame += 1
        rl = len(self.rom)
        core = getattr(emu, "core", None)
        if core is not None and self.frame % 8 == 0 and not any(self.last_ptr.values()):
            # a state from just before any scene, so "replay" can start the conversation again
            self._idle = bytes(core.save_raw_state())
        for a in self.ctx:
            b = emu.read(a, CTX_SIZE)
            mode = b[1]
            sp = struct.unpack_from("<I", b, 8)[0]
            if mode and _rom_ptr(sp, rl):
                prev = self.last_ptr.get(a, 0)
                if not prev:  # a script just started
                    self.last_text = 0  # the same message may show again (replay, talking twice)
                    self._scene = self.seq
                    if self._idle is not None:
                        self.scenes[self.seq] = self._idle
                        for old in sorted(self.scenes)[:-30]:
                            del self.scenes[old]
                    self._event("skript", sp - ROM, emu=emu)
                self.last_ptr[a] = sp
            else:
                self.last_ptr[a] = 0
            d0 = struct.unpack_from("<I", b, 0x64)[0]
            if _rom_ptr(d0, rl) and d0 != self.last_text and (d0 - ROM) in self.text_starts:
                self.last_text = d0
                self._event("text", d0 - ROM, emu=emu)
        if self.frame % 15 == 7 and bytes(self.rom[0xAC:0xAF]) not in OTHER_LAYOUT:
            self._watch_state(emu)
        if self.header_addr is not None and self.frame % 15 == 0:
            k = struct.unpack("<III", emu.read(self.header_addr, 12))
            if k in self.keys:
                m = self.keys[k]
            else:
                m = self._resolve(emu, k) if _rom_ptr(k[0], rl) else None
            if m is not None and m is not self.last_map:
                self.last_map = m
                self._event("karte", m.header, karte=m)

    def _watch_state(self, emu) -> None:
        """Which story flags and vars changed since the last look (setflag, setvar in the scripts)."""
        p = save_block1(emu)
        if p is None:
            return
        f = emu.read(p + FLAGS_OFF, FLAGS_LEN)
        v = emu.read(p + VARS_OFF, VARS_LEN)
        if self._flags is not None:
            changes = diff_flags(self._flags, f)
            vchanges = diff_vars(self._vars, v)
            # Only changes made by a script count. What changes while no script runs is a counter (steps,
            # play time, day/night) and stays muted from then on. A whole block flipping is a save load.
            recent = any(self.last_ptr.values()) or self.frame - self._script_frame <= 30
            if 0 < len(changes) <= 24:
                for flag, on in changes:
                    if not recent:
                        self._noisy.add(("f", flag))
                    elif ("f", flag) not in self._noisy:
                        self._event("flag", flag, emu=emu, extra={"an": on})
            if 0 < len(vchanges) <= 24:
                for var, a, b in vchanges:
                    if not recent:
                        self._noisy.add(("v", var))
                    elif ("v", var) not in self._noisy:
                        self._event("var", var, emu=emu, extra={"alt": a, "neu": b})
        self._flags, self._vars = f, v

    def _resolve(self, emu, k: tuple[int, int, int]):
        """A header the group table did not list: find it in the ROM, name it by the save's map id."""
        from glyphwerk.desk.maps import map_at
        pat = struct.pack("<III", *k)
        h = self.rom.find(pat)
        while h >= 0 and h % 4:
            h = self.rom.find(pat, h + 1)
        group = num = -1
        try:
            p = struct.unpack("<I", emu.read(SAVE_BLOCK1_PTR, 4))[0]
            if EWRAM <= p < EWRAM + 0x40000:
                group, num = emu.read(p + 4, 2)
        except Exception:
            pass
        m = map_at(self.rom, h, group, num, self.names) if h >= 0 else None
        self.keys[k] = m  # also remembers "not found" (None), so the ROM is searched once per header
        if m is not None:
            self.extra.append(m)
            if self.places is not None:
                self.places.add(m)
        return m

    # ---------- which event of the current map started this? ----------
    def _targets(self, entry: int, depth: int = 2) -> list[int]:
        """The entry script and the blocks it jumps or calls to (goto/call/if), two levels deep."""
        out, todo, rl = [entry], [entry], len(self.rom)
        for _ in range(depth):
            nxt = []
            for s in todo:
                blk = self.rom[s:s + 0x100]
                for i in range(len(blk) - 5):
                    op = blk[i]
                    if op in (0x04, 0x05):
                        v = struct.unpack_from("<I", blk, i + 1)[0]
                    elif op in (0x06, 0x07) and i + 6 <= len(blk):
                        v = struct.unpack_from("<I", blk, i + 2)[0]
                    else:
                        continue
                    if _rom_ptr(v, rl) and v - ROM not in out:
                        out.append(v - ROM)
                        nxt.append(v - ROM)
                    if op == 0x05:  # goto ends the block
                        break
            todo = nxt[:12]
        return out

    def _map_entries(self, m) -> list[tuple[int, str, tuple[int, int] | None]]:
        ent = [(o["script"], f"Figur {o['id']} ({o['x']},{o['y']})", (o["x"], o["y"]))
               for o in m.objects if o["script"] >= 0]
        ent += [(s["script"], f"Schild ({s['x']},{s['y']})", (s["x"], s["y"])) for s in m.signs if s.get("script", -1) >= 0]
        ent += [(c["script"], f"Feld ({c['x']},{c['y']})", (c["x"], c["y"])) for c in m.coords if c["script"] >= 0]
        ent += [(s, "Kartenskript", None) for s in m.map_scripts]
        return ent

    def attribute(self, adr: int, text: int | None = None, pos: dict | None = None) -> dict | None:
        """The event on the current map whose script (or a block it jumps to) runs ``adr`` or shows ``text``.

        Several events can share a text; then the one next to the player wins. If none of the map's scripts
        reaches the address (hacks assign some scripts at run time, e.g. a partner who follows you), the
        event next to the player is named as a guess ("sicher": false)."""
        m = self.last_map
        if m is None:
            return self.places.where(adr) if self.places else None
        key = (m.group, m.num, m.header)
        if key not in self._tcache:
            self._tcache[key] = [(e, w, xy, self._targets(e)) for e, w, xy in self._map_entries(m)]
        pat = struct.pack("<I", text + ROM) if text is not None else None
        hits = [(e, w, xy) for e, w, xy, ts in self._tcache[key]
                if any(t <= adr < t + 0x100 or (pat and pat in self.rom[t:t + 0x100]) for t in ts)]

        def near(xy):
            return pos is not None and xy is not None and abs(xy[0] - pos["x"]) + abs(xy[1] - pos["y"]) <= 1

        def out(e, w, sure, extra=None):
            d = {"karte": m.label, "group": m.group, "num": m.num, "wo": w, "sicher": sure, "script": f"{e:07X}"}
            if extra:
                d["auch"] = extra
            return d

        if len(hits) == 1:
            return out(*hits[0][:2], True)
        if hits:
            close = [h for h in hits if near(h[2])]
            best = close[0] if close else hits[0]
            return out(best[0], best[1], len(close) == 1, [h[1] for h in hits if h is not best][:6])
        close = [(e, w, xy) for e, w, xy, _ in self._tcache[key] if near(xy) and xy != (pos["x"], pos["y"])]
        if close:
            return out(close[0][0], close[0][1] + " · neben dir", False)
        return self.places.where(adr) if self.places else None

    def _pos(self, emu) -> dict | None:
        m = self.last_map
        try:
            p = struct.unpack("<I", emu.read(SAVE_BLOCK1_PTR, 4))[0]
            if EWRAM <= p < EWRAM + 0x40000:
                x, y = struct.unpack("<hh", emu.read(p, 4))
                if m is not None and 0 <= x < m.width and 0 <= y < m.height:
                    return {"x": x, "y": y}
        except Exception:  # position is a bonus, never an error
            return None
        return None

    def _event(self, kind: str, adr: int, karte=None, emu=None, extra: dict | None = None) -> None:
        e = {"nr": self.seq, "frame": self.frame, "art": kind, "adr": f"{adr:07X}"}
        if emu is not None and hasattr(emu, "frame_no"):
            e["bild"] = emu.frame_no  # emulator frame: "replay the scene" rewinds to just before it
        pos = self._pos(emu) if emu is not None else None
        if kind == "karte":
            e.update(karte=karte.label, id=f"{karte.group}.{karte.num}")
        elif kind in ("flag", "var"):
            e["adr"] = f"0x{adr:04X}"
            e.update(extra or {})
            recent = any(self.last_ptr.values()) or self.frame - self._script_frame <= 30
            e["ort"] = self.cur_ort if recent else None
        elif kind == "skript":
            e["ort"] = self.cur_ort = self.attribute(adr, pos=pos)
            self._script_frame = self.frame
        else:
            e["text"] = self.decode_text(adr)
            # a message belongs to the script that is running; only without one guess from the text
            running = any(self.last_ptr.values())
            e["ort"] = self.cur_ort if running and self.cur_ort else self.attribute(-1, adr, pos=pos)
        if pos:
            e["pos"] = pos
        if kind in ("skript", "text") and self._scene in self.scenes:
            e["szene"] = self._scene  # replay from just before this scene
        with self.lock:
            self.seq += 1
            self.history.appendleft(e)

    # ---------- snapshot for the UI ----------
    def state(self, emu) -> dict:
        m = self.last_map
        pos = self._pos(emu)
        game_id = None
        try:  # the map number the game itself uses (differs from ours for maps outside the master table)
            p = save_block1(emu)
            if p:
                g, n = emu.read(p + 4, 2)
                game_id = f"{g}.{n}"
        except Exception:
            game_id = None
        running = [{"ctx": f"{a:08X}", "adr": f"{v - ROM:07X}",
                    "ort": self.attribute(v - ROM, pos=pos)}
                   for a, v in self.last_ptr.items() if v]
        with self.lock:
            hist = list(self.history)
        return {"aktiv": True, "hinweis": self.note, "kontexte": [f"{a:08X}" for a in self.ctx],
                "karte": {"label": m.label, "id": f"{m.group}.{m.num}", "breite": m.width, "hoehe": m.height,
                          "im_spiel": game_id}
                if m is not None else None,
                "pos": pos, "laeuft": running, "verlauf": hist, "seq": self.seq}
