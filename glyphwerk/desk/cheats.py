"""Developer cheats for testing: formats, safety levels, a cheat profile per ROM hack, and the RAM search.

A cheat is a list of operations, applied every frame while it is on (like a CodeBreaker code), or once as a live
ROM patch that can be taken back. Every cheat carries a description, where it came from, and a safety level:

* ``sicher``   - checked on this ROM, only RAM the game rewrites anyway, or a ROM patch guarded by a byte pattern
* ``vorsicht`` - works, but can leave the save in a state the story does not expect (items, money, flags)
* ``riskant``  - unchecked or known to break things; off by default, needs a confirmation in the UI

Built-in developer cheats are found by code pattern in the loaded ROM and refuse to run when the pattern is
missing or appears twice (fail closed), so they never write to the wrong place in another hack.

Formats read: raw ``AAAAAAAA:VV``, CodeBreaker (unencrypted, types 3/8/4/2/6/7/A/D), mGBA ``.cheats`` files,
GameShark/Action Replay v1-v3 (TEA-encrypted; decrypted, then the common write types).
"""

from __future__ import annotations

import json
import re
import struct
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

LEVELS = ("sicher", "vorsicht", "riskant")


@dataclass
class Op:
    kind: str            # write8/16/32, or16, and16, if16eq, if16ne, rompatch
    addr: int
    value: int = 0
    data: str = ""       # hex, for rompatch
    expect: str = ""     # hex, for rompatch: what must be there before


@dataclass
class Cheat:
    id: str
    name: str
    beschreibung: str = ""
    kategorie: str = "Allgemein"
    sicherheit: str = "riskant"
    quelle: str = ""
    geprueft: str = ""          # date + ROM crc it was checked on, empty = never
    code: str = ""              # the original text, kept as given
    format: str = ""
    ops: list[Op] = field(default_factory=list)
    eingebaut: bool = False
    fehler: str = ""
    variablen: list[str] = field(default_factory=list)   # placeholders in the code (XXXX, YYYY ...): asked on switch-on

    def to_dict(self) -> dict:
        d = asdict(self)
        d["ops"] = [asdict(o) for o in self.ops]
        return d

    @classmethod
    def from_dict(cls, d: dict) -> Cheat:
        d = dict(d)
        ops = [Op(**o) for o in d.pop("ops", [])]
        known = {k: v for k, v in d.items() if k in cls.__dataclass_fields__}
        return cls(ops=ops, **known)


# ---------------------------------------------------------------- formats
# X, Y, Z, V, N are no hex digits, so a run of them is a placeholder even inside a word ("00XX")
PLACEHOLDER = re.compile(r"(X{2,8}|Y{2,8}|Z{2,8}|V{2,8}|N{2,8})")


def placeholders(code: str) -> list[str]:
    """Placeholder tokens in a code, in order of first appearance (XXXX = a value the user picks)."""
    return list(dict.fromkeys(PLACEHOLDER.findall(code.upper())))


def fill(code: str, werte: dict) -> str:
    return PLACEHOLDER.sub(lambda m: str(werte.get(m.group(1), m.group(1))).upper(), code.upper())


TEA_KEYS = {"gsa": (0x09F4FBBD, 0x9681884A, 0x352027E9, 0xF3DEE5A7),
            "par3": (0x7AA9648F, 0x7FAE6994, 0xC0EFAAD5, 0x42712C57)}
M32 = 0xFFFFFFFF


def tea_decrypt(a: int, d: int, k) -> tuple[int, int]:
    s = 0xC6EF3720
    for _ in range(32):
        d = (d - (((a << 4) + k[2]) ^ (a + s) ^ ((a >> 5) + k[3]))) & M32
        a = (a - (((d << 4) + k[0]) ^ (d + s) ^ ((d >> 5) + k[1]))) & M32
        s = (s - 0x9E3779B9) & M32
    return a, d


def _pairs(text: str) -> list[tuple[str, str]]:
    out = []
    for line in text.splitlines():
        line = line.split("#")[0].split("//")[0].strip()
        m = re.fullmatch(r"([0-9A-Fa-f]{8})[\s:]+([0-9A-Fa-f]{2,8})", line)
        if m:
            out.append((m.group(1).upper(), m.group(2).upper()))
        elif line:
            raise ValueError(f"Zeile nicht lesbar: {line[:40]}")
    return out


def _ram(addr: int) -> bool:
    return 0x02000000 <= addr < 0x02040000 or 0x03000000 <= addr < 0x03008000


def parse_raw(text: str) -> list[Op]:
    ops = []
    for a, v in _pairs(text):
        addr = int(a, 16)
        width = {2: 8, 4: 16, 8: 32}.get(len(v))
        if not width:
            raise ValueError(f"Wertbreite {len(v)} Zeichen")
        if not _ram(addr):
            raise ValueError(f"{a} liegt nicht im RAM")
        ops.append(Op(f"write{width}", addr, int(v, 16)))
    return ops


def parse_codebreaker(text: str) -> list[Op]:
    ops: list[Op] = []
    pairs = _pairs(text)
    i = 0
    while i < len(pairs):
        a, v = pairs[i]
        t, addr, val = int(a[0], 16), int(a, 16) & 0x0FFFFFFF, int(v, 16)
        if t == 0 or t == 1 or t == 9:          # master code / encryption seed / ID: nothing to do per frame
            pass
        elif t == 3:
            ops.append(Op("write8", addr, val & 0xFF))
        elif t == 8:
            ops.append(Op("write16", addr, val & 0xFFFF))
        elif t == 2:
            ops.append(Op("or16", addr, val & 0xFFFF))
        elif t == 6:
            ops.append(Op("and16", addr, val & 0xFFFF))
        elif t == 7 or t == 0xD:
            ops.append(Op("if16eq", addr, val & 0xFFFF))
        elif t == 0xA:
            ops.append(Op("if16ne", addr, val & 0xFFFF))
        elif t == 4:                            # slide: 4aaaaaaa vvvv / xxxxcccc iiii
            if i + 1 >= len(pairs):
                raise ValueError("Slide-Code ohne zweite Zeile")
            b, inc = pairs[i + 1]
            vinc, count, ainc = int(b[:4], 16), int(b[4:], 16), int(inc, 16)
            if count > 4096:
                raise ValueError("Slide-Code zu lang")
            for k in range(count):
                ops.append(Op("write16", addr + k * ainc, (val + k * vinc) & 0xFFFF))
            i += 1
        else:
            raise ValueError(f"CodeBreaker-Typ {t:X} wird nicht unterstützt")
        i += 1
    for o in ops:
        if not _ram(o.addr):
            raise ValueError(f"{o.addr:08X} liegt nicht im RAM")
    return ops


def parse_encrypted(text: str) -> tuple[list[Op], str]:
    """GameShark v1/v2 or Action Replay v3: decrypt each line with both keys, keep the one that gives RAM writes."""
    pairs = _pairs(text)
    for name, key in TEA_KEYS.items():
        ops = []
        dec = [tea_decrypt(int(a, 16), int(v, 16), key) for a, v in pairs]
        try:
            k = 0
            while k < len(dec):
                pa, pd = dec[k]
                k += 1
                # Action Replay v3 ROM patch: 00000000 18aaaaaa / 0000vvvv 00000000 (18/1A/1C/1E = patch slot 1-4)
                if name == "par3" and pa == 0 and (pd >> 24) in (0x18, 0x1A, 0x1C, 0x1E):
                    if k >= len(dec) or dec[k][1] != 0:
                        raise ValueError
                    ops.append(Op("rompatch", 0x08000000 + ((pd & 0xFFFFFF) << 1),
                                  data=struct.pack("<H", dec[k][0] & 0xFFFF).hex()))
                    k += 1
                    continue
                if name == "gsa":
                    typ, addr = pa >> 28, pa & 0x0FFFFFFF
                    width = {0: 8, 1: 16, 2: 32}.get(typ)
                    if typ == 6:
                        rom = ((addr << 1) & 0x01FFFFFF)
                        ops.append(Op("rompatch", 0x08000000 + rom, data=struct.pack("<H", pd & 0xFFFF).hex()))
                        continue
                    if width is None or not _ram(addr):
                        raise ValueError
                    ops.append(Op(f"write{width}", addr, pd & ((1 << width) - 1)))
                else:
                    if pa == 0 and pd == 0:
                        continue
                    addr = ((pa << 4) & 0x0F000000) | (pa & 0x000FFFFF)
                    width = {0: 8, 1: 16, 2: 32}.get((pa >> 25) & 3)
                    if (pa >> 27) & 0x1F not in (0,) or width is None or not _ram(addr):
                        raise ValueError
                    ops.append(Op(f"write{width}", addr, pd & ((1 << width) - 1)))
        except ValueError:
            continue
        if ops:
            return ops, name
    raise ValueError("verschlüsselter Code: weder GameShark v1/v2 noch Action Replay v3 ergibt RAM-Schreibzugriffe")


def parse_any(text: str, fmt: str = "auto") -> tuple[list[Op], str]:
    tries = [fmt] if fmt != "auto" else ["raw", "codebreaker", "encrypted"]
    last = ""
    for f in tries:
        try:
            if f == "raw":
                if any(len(v) > 4 and a[0] in "38" for a, v in _pairs(text)):
                    raise ValueError("sieht nach CodeBreaker aus")
                return parse_raw(text), "raw"
            if f == "codebreaker":
                return parse_codebreaker(text), "codebreaker"
            if f == "encrypted":
                ops, name = parse_encrypted(text)
                return ops, name
        except ValueError as exc:
            last = str(exc)
    raise ValueError(last or "Format unbekannt")


def parse_mgba_cheats(text: str) -> list[dict]:
    """mGBA's .cheats file: '# Name' starts a cheat, '!...' are directives, code lines follow."""
    out, cur = [], None
    for line in text.splitlines():
        s = line.strip()
        if s.startswith("#"):
            cur = {"name": s.lstrip("#").strip() or "Ohne Namen", "lines": [], "fmt": "auto"}
            out.append(cur)
        elif s.startswith("!"):
            if cur is not None and s[1:].lower().startswith(("gsa", "par")):
                cur["fmt"] = "encrypted"
            elif cur is not None and s[1:].lower().startswith("cb"):
                cur["fmt"] = "codebreaker"
        elif s and cur is not None:
            cur["lines"].append(s)
    return [{"name": c["name"], "code": "\n".join(c["lines"]), "fmt": c["fmt"]} for c in out if c["lines"]]


# ---------------------------------------------------------------- built-in developer cheats
def _unique(rom: bytes, pattern: bytes) -> int:
    i = rom.find(pattern)
    if i < 0:
        raise ValueError("Code-Muster fehlt in dieser ROM")
    if rom.find(pattern, i + 1) >= 0:
        raise ValueError("Code-Muster kommt mehrfach vor")
    return i


def builtin(rom: bytes) -> list[Cheat]:
    """Developer cheats located in this ROM by code pattern. A cheat whose pattern is not unique comes back
    with ``fehler`` set and cannot be switched on."""
    out = []

    def add(cid, name, text, level, source, make):
        c = Cheat(cid, name, text, "Entwickler", level, source, eingebaut=True, format="eingebaut")
        try:
            c.ops = make()
        except ValueError as exc:
            c.fehler = str(exc)
        out.append(c)

    def wand_fr():
        # RemoveWalkThroughWallCheat in the CFRU hook: ldr r0,=0x3FF; cmp r1,r0; beq; movs r0,#0xC0 -> movs r0,#0
        i = _unique(rom, bytes.fromhex("0448814203D0C0200001")) + 6
        return [Op("rompatch", 0x08000000 + i, data="0020", expect="c020")]

    add("dev.durch_waende", "Durch Wände gehen",
        "Die Kollision mit Wänden und Wasser meldet immer frei; Figuren bleiben Hindernis. ROM-Patch nur im Emulator, "
        "ausschalten stellt die Originalbytes wieder her. Gefunden über das Code-Muster im CFRU-Haken.",
        "sicher", "Spielwerk-Labor R56 (I3 geprüft)", wand_fr)

    def wand_dm():
        off = 0x05BC4E
        if rom[off:off + 2] != bytes.fromhex("0078"):
            raise ValueError("an 0x0805BC4E steht nicht ldrb r0,[r0] (andere ROM)")
        return [Op("rompatch", 0x08000000 + off, data="0020", expect="0078")]

    add("dev.durch_alles", "Durch alles gehen (DMkiller)",
        "Wie oben, aber auch durch Figuren. Für Kartentests; Figuren-Skripte können dabei übersprungen werden.",
        "vorsicht", "DMkiller, Action Replay v3 entschlüsselt", wand_dm)

    def beg_aus():
        _unique(rom, bytes.fromhex("0149087070470000DC860302"))   # DisableWildEncounters -> 0x020386DC
        return [Op("if8in01", 0x020386DC), Op("write8", 0x020386DC, 1)]

    add("dev.keine_begegnungen", "Keine wilden Begegnungen",
        "Setzt sWildEncountersDisabled jedes Bild auf 1. Nur wenn der Wert vorher 0 oder 1 ist (sonst passiert nichts).",
        "sicher", "DMkiller, Action Replay v3 entschlüsselt", beg_aus)

    def beg_sofort():
        _unique(rom, bytes.fromhex("024800220021C18002727047D0860302"))
        return [Op("write16", 0x020386D6, 0xFFFF), Op("write16", 0x020386D8, 0xFFFF)]

    add("dev.begegnung_sofort", "Wilde Begegnung beim nächsten Schritt",
        "Setzt encounterRateBuff und den Schrittzähler hoch, die nächste Wiese löst sofort einen Kampf aus.",
        "sicher", "DMkiller, Action Replay v3 entschlüsselt", beg_sofort)
    return out


# ---------------------------------------------------------------- applying
class Runner:
    """Turns cheats on and off in an Emulator; RAM cheats run every frame, ROM patches once."""

    def __init__(self, emu):
        self.emu = emu
        self.on: dict[str, Cheat] = {}

    def enable(self, cheat: Cheat, werte: dict | None = None) -> None:
        if cheat.fehler:
            raise ValueError(cheat.fehler)
        if cheat.variablen:
            werte = werte or {}
            missing = [v for v in cheat.variablen if not re.fullmatch(f"[0-9A-Fa-f]{{{len(v)}}}", str(werte.get(v, "")))]
            if missing:
                raise ValueError("Wert fehlt für " + ", ".join(missing) + " (Hex, gleiche Länge wie der Platzhalter)")
            ops, _ = parse_any(fill(cheat.code, werte), cheat.format or "auto")
            cheat = Cheat(**{**cheat.__dict__, "ops": ops})
        ram = [o for o in cheat.ops if o.kind != "rompatch"]
        try:
            for o in cheat.ops:
                if o.kind == "rompatch":
                    self.emu.patch_rom(cheat.id, o.addr - 0x08000000, bytes.fromhex(o.data),
                                       expect=bytes.fromhex(o.expect) if o.expect else None)
        except Exception:
            self.emu.unpatch_rom(cheat.id)  # all or nothing: no half-applied cheat stays in the ROM
            raise
        if ram:
            self.emu.frame_hooks[cheat.id] = lambda emu, ops=ram: apply_ops(emu, ops)
        self.on[cheat.id] = cheat

    def disable(self, cid: str) -> None:
        self.emu.frame_hooks.pop(cid, None)
        self.emu.unpatch_rom(cid)
        self.on.pop(cid, None)


def apply_ops(emu, ops: list[Op]) -> None:
    """Called on the emulator thread with the lock held."""
    skip = False
    for o in ops:
        if skip:
            skip = False
            continue
        if o.kind.startswith("if"):
            if o.kind == "if8in01":
                ok = emu.read(o.addr, 1)[0] in (0, 1)
                if not ok:
                    return  # fail closed: the address does not hold what we expect, write nothing
                continue
            cur = struct.unpack("<H", emu.read(o.addr, 2))[0]
            skip = (cur != o.value) if o.kind == "if16eq" else (cur == o.value)
            continue
        if o.kind == "write8":
            emu.write(o.addr, bytes([o.value & 0xFF]))
        elif o.kind == "write16":
            emu.write(o.addr, struct.pack("<H", o.value & 0xFFFF))
        elif o.kind == "write32":
            emu.write(o.addr, struct.pack("<I", o.value & 0xFFFFFFFF))
        elif o.kind in ("or16", "and16"):
            cur = struct.unpack("<H", emu.read(o.addr, 2))[0]
            new = cur | o.value if o.kind == "or16" else cur & o.value
            emu.write(o.addr, struct.pack("<H", new))


# ---------------------------------------------------------------- the cheat profile of one hack
class CheatBook:
    """``cheats.json`` of one hack profile: the user's own cheats plus imported ones. Built-ins are not stored."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self.cheats: dict[str, Cheat] = {}
        self.removed: list[dict] = []
        if self.path.exists():
            data = json.loads(self.path.read_text(encoding="utf-8"))
            for d in data.get("cheats", []):
                c = Cheat.from_dict(d)
                self.cheats[c.id] = c
            self.removed = data.get("entfernt", [])

    def remove(self, cid: str) -> Cheat:
        """Take a cheat out of the list; it stays in the file under 'entfernt' and can be brought back."""
        c = self.cheats.pop(cid)
        self.removed.append({**c.to_dict(), "entfernt_am": time.strftime("%Y-%m-%d %H:%M")})
        self.save()
        return c

    def restore(self, cid: str) -> Cheat:
        for k, d in enumerate(self.removed):
            if d["id"] == cid:
                c = Cheat.from_dict({x: v for x, v in d.items() if x != "entfernt_am"})
                self.cheats[c.id] = c
                del self.removed[k]
                self.save()
                return c
        raise KeyError(cid)

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        body = {"format": "glyphwerk-cheats/1", "cheats": [c.to_dict() for c in self.cheats.values()],
                "entfernt": self.removed}
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(body, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(self.path)

    def add(self, name: str, code: str, beschreibung: str = "", kategorie: str = "Eigene", sicherheit: str = "riskant",
            quelle: str = "eigene Eingabe", fmt: str = "auto") -> Cheat:
        variablen = placeholders(code)
        # a template is checked with zeros in its placeholders; the real values come when it is switched on
        ops, used = parse_any(fill(code, {v: "0" * len(v) for v in variablen}), fmt)
        if variablen:
            ops = []
        if sicherheit not in LEVELS:
            sicherheit = "riskant"
        cid = f"c{int(time.time() * 1000):x}"
        while cid in self.cheats:
            cid += "x"
        c = Cheat(cid, name.strip() or "Ohne Namen", beschreibung, kategorie, sicherheit, quelle, "", code, used, ops,
                  variablen=variablen)
        self.cheats[cid] = c
        self.save()
        return c

    def import_text(self, text: str, quelle: str) -> dict:
        """Import a pasted text or a downloaded page: mGBA .cheats, glyphwerk-cheats JSON, or plain code blocks."""
        added, failed = [], []
        s = text.strip()
        if s.startswith("{") and '"glyphwerk-cheats/1"' in s:
            for d in json.loads(s).get("cheats", []):
                try:
                    c = self.add(d.get("name", ""), d.get("code", ""), d.get("beschreibung", ""), d.get("kategorie", "Import"),
                                 "riskant", quelle)
                    added.append(c.name)
                except ValueError as exc:
                    failed.append(f"{d.get('name', '?')}: {exc}")
            return {"added": added, "failed": failed}
        blocks = parse_mgba_cheats(s) if "\n#" in "\n" + s else []
        if not blocks:
            # a web page or a list: every run of code lines with the text line above it as name
            name, lines = "", []
            for line in s.splitlines() + [""]:
                if re.fullmatch(r"\s*[0-9A-Fa-f]{8}[\s:]+[0-9A-Fa-f]{2,8}\s*", line):
                    lines.append(line.strip())
                    continue
                if lines:
                    blocks.append({"name": name or "Import", "code": "\n".join(lines), "fmt": "auto"})
                    lines = []
                t = re.sub(r"<[^>]+>", " ", line).strip(" :-\t")
                if t:
                    name = t[:60]
        for b in blocks[:500]:
            try:
                c = self.add(b["name"], b["code"], "", "Import", "riskant", quelle, b["fmt"])
                added.append(c.name)
            except ValueError as exc:
                failed.append(f"{b['name']}: {exc}")
        return {"added": added, "failed": failed}


# ---------------------------------------------------------------- RAM search (our own cheat search)
class RamSearch:
    """Classic cheat search over EWRAM and IWRAM: start, then narrow with equal/greater/less/changed/unchanged."""

    REGIONS = (("wram", 0x02000000), ("iwram", 0x03000000))

    def __init__(self):
        self.width = 1
        self.candidates: dict[int, int] | None = None
        self.last: dict[str, bytes] = {}
        self.steps: list[str] = []

    def _dump(self, emu) -> dict[str, bytes]:
        with emu.lock:
            return {name: bytes(emu.block(name)[0]) for name, _ in self.REGIONS}

    def _values(self, dump: dict[str, bytes]) -> dict[int, int]:
        fmt = {1: "B", 2: "H", 4: "I"}[self.width]
        out = {}
        for name, base in self.REGIONS:
            data = dump[name]
            vals = struct.unpack(f"<{len(data) // self.width}{fmt}", data[:len(data) // self.width * self.width])
            for i, v in enumerate(vals):
                out[base + i * self.width] = v
        return out

    def start(self, emu, width: int) -> dict:
        self.width = width if width in (1, 2, 4) else 1
        self.last = self._dump(emu)
        self.candidates = None
        self.steps = [f"Start ({self.width} Byte)"]
        return self.summary()

    def _current(self, emu) -> tuple[dict[int, int], dict[int, int]]:
        old = self._values(self.last)
        dump = self._dump(emu)
        new = self._values(dump)
        self.last = dump
        return old, new

    def narrow(self, emu, how: str, value: int | None = None) -> dict:
        if not self.last:
            raise ValueError("erst Suche starten")
        old, new = self._current(emu)
        keys = self.candidates.keys() if self.candidates is not None else new.keys()
        test = {
            "gleich": lambda a, o: a == value,
            "ungleich": lambda a, o: a != value,
            "groesser": lambda a, o: a > o,
            "kleiner": lambda a, o: a < o,
            "geaendert": lambda a, o: a != o,
            "unveraendert": lambda a, o: a == o,
            "plus": lambda a, o: a - o == value,
            "minus": lambda a, o: o - a == value,
        }[how]
        self.candidates = {k: new[k] for k in keys if test(new[k], old[k])}
        self.steps.append(how + (f" {value}" if value is not None else ""))
        return self.summary()

    def summary(self, limit: int = 200) -> dict:
        c = self.candidates
        rows = [] if c is None else [{"addr": f"{a:08X}", "value": v} for a, v in list(c.items())[:limit]]
        return {"width": self.width, "count": None if c is None else len(c), "rows": rows, "steps": self.steps}

    def as_cheat_code(self, addr: int, value: int) -> str:
        return f"{addr:08X}:{value:0{self.width * 2}X}"
