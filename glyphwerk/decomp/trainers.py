"""Trainers of a decomp project.

* ``src/data/trainers.party`` - pokeemerald-expansion's text format (``=== TRAINER_X ===``, ``Key: Value`` lines, then
  one block per Pokémon in Showdown style)
* ``src/data/trainers.h`` + ``src/data/trainer_parties.h`` - the C format of pokeemerald, pokefirered and older
  expansion versions
"""

from __future__ import annotations

import re
from pathlib import Path

from glyphwerk.decomp import cparse


def read_trainers(root: Path) -> dict:
    party = root / "src/data/trainers.party"
    c = root / "src/data/trainers.h"
    if party.is_file():
        return {"quelle": party.relative_to(root).as_posix(), "format": "party",
                "rows": parse_party(party.read_text(encoding="utf-8", errors="replace"), "src/data/trainers.party")}
    if c.is_file():
        return {"quelle": c.relative_to(root).as_posix(), "format": "c", "rows": _from_c(root, c)}
    return {"quelle": None, "grund": "weder src/data/trainers.party noch src/data/trainers.h", "rows": []}


# ---------------------------------------------------------------- .party (pokeemerald-expansion)
_HEAD = re.compile(r"=+\s*([A-Za-z0-9_]+)\s*=+")


def _mon_head(s: str) -> dict:
    item = None
    if "@" in s:
        s, _, item = s.partition("@")
        s, item = s.strip(), item.strip() or None
    gender = None
    m = re.search(r"\s*\(([MF])\)\s*$", s)
    if m:
        gender, s = m.group(1), s[:m.start()].strip()
    m = re.fullmatch(r"(.+?)\s*\(([^()]+)\)", s)
    nick, species = (m.group(1).strip(), m.group(2).strip()) if m else (None, s.strip())
    return {"species": species, "nickname": nick, "gender": gender, "item": item, "level": None, "moves": [],
            "attrs": {}}


def parse_party(text: str, source: str = "trainers.party") -> list[dict]:
    text = re.sub(r"/\*.*?\*/", lambda m: "\n" * m.group(0).count("\n"), text, flags=re.S)
    trainers: list[dict] = []
    cur = mon = None
    in_header = False
    for no, raw in enumerate(text.splitlines(), 1):
        s = raw.strip()
        if s.startswith(("#", "//")):
            continue
        m = _HEAD.fullmatch(s)
        if m:
            cur = {"id": m.group(1), "datei": source, "zeile": no, "attrs": {}, "mons": []}
            trainers.append(cur)
            mon, in_header = None, True
            continue
        if cur is None:
            continue
        if not s:
            in_header = False if cur["attrs"] or cur["mons"] else in_header
            mon = None
            continue
        if in_header:
            k, sep, v = s.partition(":")
            if sep:
                cur["attrs"][k.strip()] = v.strip()
                continue
            in_header = False
        if mon is None:
            mon = _mon_head(s)
            cur["mons"].append(mon)
            continue
        if s.startswith("-"):
            mon["moves"].append(s.lstrip("- ").strip())
            continue
        k, sep, v = s.partition(":")
        if sep:
            k, v = k.strip(), v.strip()
            if k == "Level" and v.isdigit():
                mon["level"] = int(v)
            else:
                mon["attrs"][k] = v
        elif s.endswith(" Nature"):
            mon["attrs"]["Nature"] = s[:-7].strip()
    for t in trainers:
        a = t["attrs"]
        double = a.get("Double Battle", "").lower() in ("yes", "true") or a.get("Battle Type", "").lower() == "doubles"
        t.update({"name": a.get("Name", ""), "klasse": a.get("Class", ""), "bild": a.get("Pic", ""),
                  "doppel": double, "items": [x.strip() for x in a.get("Items", "").split("/") if x.strip()],
                  "ai": a.get("AI", "")})
    return trainers


# ---------------------------------------------------------------- C (pokeemerald, pokefirered)
def _mons_from_c(fields: list[dict]) -> list[dict]:
    out = []
    for f in fields:
        lvl = cparse.value(f.get("lvl", f.get("level", "")))
        moves = [m for m in cparse.identifiers(f.get("moves", "")) if m != "MOVE_NONE"]
        item = (f.get("heldItem") or "").strip()
        out.append({"species": f.get("species", "").strip(), "nickname": None, "gender": None,
                    "item": item if item not in ("", "ITEM_NONE", "0") else None,
                    "level": lvl if isinstance(lvl, int) else None,
                    "moves": moves,
                    "attrs": {k: v for k, v in f.items() if k not in ("species", "lvl", "level", "heldItem", "moves")}})
    return out


def _from_c(root: Path, path: Path) -> list[dict]:
    src = cparse.clean(path.read_text(encoding="utf-8", errors="replace"))
    parties: dict[str, list[dict]] = {}
    for rel in ("src/data/trainer_parties.h",):
        p = root / rel
        if p.is_file():
            psrc = cparse.clean(p.read_text(encoding="utf-8", errors="replace"))
            for name, (s, e, _line) in cparse.array_blocks(psrc).items():
                parties[name] = _mons_from_c(cparse.positional(psrc[s:e]))
    arrays = cparse.array_blocks(src, r"gTrainers\w*")
    start, end = (arrays[max(arrays, key=lambda k: arrays[k][1] - arrays[k][0])][:2]) if arrays else (0, len(src))
    rel = path.relative_to(root).as_posix()
    rows = []
    for e in cparse.designated(src, start, end):
        party_ids = [i for i in cparse.identifiers(e.raw("party")) if i in parties]
        rows.append({"id": e.key, "datei": rel, "zeile": e.line,
                     "name": e.get("trainerName", "") if isinstance(e.get("trainerName", ""), str) else "",
                     "klasse": e.raw("trainerClass"), "bild": e.raw("trainerPic"),
                     "doppel": e.get("doubleBattle") is True,
                     "items": [i for i in cparse.identifiers(e.raw("items")) if i != "ITEM_NONE"],
                     "ai": e.raw("aiFlags"), "party": party_ids[0] if party_ids else "",
                     "mons": parties.get(party_ids[0], []) if party_ids else [], "attrs": {}})
    return rows
