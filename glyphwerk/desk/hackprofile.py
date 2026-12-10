"""One profile per ROM hack: how to recognise it, its language profiles, its cheats, its save folders.

Profiles live in ``~/.glyphwerk/desk/hacks/<id>/`` (or ``$GLYPHWERK_HOME``), never in the repository, because they
point at local files. A profile holds:

* ``profil.json`` - name, base game, the ROM identities that belong to it (CRC32, game code, title), language
  profiles (each: language, line/version, ROM file), save folders, the game profile of the pipeline, notes
* ``cheats.json`` - the hack's cheat book (see :mod:`glyphwerk.desk.cheats`)
* ``edits.json`` - pending edits made in the studio (items, prices, shops, names), applied live and on export
"""

from __future__ import annotations

import json
import os
import re
import time
import zlib
from pathlib import Path


def home() -> Path:
    return Path(os.environ.get("GLYPHWERK_HOME") or Path.home() / ".glyphwerk")


def hacks_dir() -> Path:
    return home() / "desk" / "hacks"


def rom_identity(path: str | Path) -> dict:
    data = Path(path).read_bytes()
    return {"crc32": f"{zlib.crc32(data) & 0xFFFFFFFF:08x}", "code": data[0xAC:0xB0].decode("ascii", "replace"),
            "title": data[0xA0:0xAC].split(b"\0")[0].decode("ascii", "replace"), "size": len(data),
            "file": str(Path(path)), "name": Path(path).name}


def _slug(s: str) -> str:
    import unicodedata
    s = unicodedata.normalize("NFKD", s.replace("ß", "ss")).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")[:40] or "hack"


class HackProfile:
    def __init__(self, pid: str, data: dict):
        self.id = pid
        self.data = data

    @property
    def folder(self) -> Path:
        return hacks_dir() / self.id

    def save(self) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        self.data["geaendert"] = time.strftime("%Y-%m-%d %H:%M")
        tmp = self.folder / "profil.tmp"
        tmp.write_text(json.dumps(self.data, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(self.folder / "profil.json")

    def to_dict(self) -> dict:
        return {"id": self.id, **self.data}

    # edits ----------------------------------------------------------
    def edits(self) -> list[dict]:
        p = self.folder / "edits.json"
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else []

    def set_edits(self, edits: list[dict]) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        tmp = self.folder / "edits.tmp"
        tmp.write_text(json.dumps(edits, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(self.folder / "edits.json")


def all_profiles() -> list[HackProfile]:
    out = []
    d = hacks_dir()
    if d.exists():
        for p in sorted(d.iterdir()):
            f = p / "profil.json"
            if f.exists():
                try:
                    out.append(HackProfile(p.name, json.loads(f.read_text(encoding="utf-8"))))
                except (OSError, ValueError):
                    continue
    return out


def find_for(identity: dict) -> tuple[HackProfile | None, dict | None]:
    """The profile and language profile that know this ROM (by CRC32)."""
    for p in all_profiles():
        for lp in p.data.get("sprachprofile", []):
            if lp.get("crc32") == identity["crc32"]:
                return p, lp
        if identity["crc32"] in p.data.get("crc32", []):
            return p, None
    return None, None


def create(name: str, identity: dict, basis: str = "", sprache: str = "", linie: str = "") -> HackProfile:
    pid = _slug(name)
    k = 2
    while (hacks_dir() / pid).exists():
        pid = f"{_slug(name)}-{k}"
        k += 1
    p = HackProfile(pid, {"format": "glyphwerk-hack/1", "name": name, "basis": basis or identity.get("code", ""),
                          "crc32": [identity["crc32"]], "sprachprofile": [], "spielstand_ordner": [],
                          "spielprofil": "", "notizen": "", "angelegt": time.strftime("%Y-%m-%d %H:%M")})
    add_language(p, identity, sprache or "?", linie)
    return p


def add_language(p: HackProfile, identity: dict, sprache: str, linie: str = "") -> dict:
    lp = {"sprache": sprache, "linie": linie, "crc32": identity["crc32"], "rom": identity["file"],
          "titel": identity["title"], "code": identity["code"]}
    p.data["sprachprofile"] = [x for x in p.data.get("sprachprofile", []) if x.get("crc32") != identity["crc32"]] + [lp]
    if identity["crc32"] not in p.data.setdefault("crc32", []):
        p.data["crc32"].append(identity["crc32"])
    p.save()
    return lp


def get(pid: str) -> HackProfile:
    f = hacks_dir() / pid / "profil.json"
    if not f.exists():
        raise FileNotFoundError(f"kein Profil {pid}")
    return HackProfile(pid, json.loads(f.read_text(encoding="utf-8")))
