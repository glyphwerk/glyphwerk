"""Opening a decomp project folder: what kind it is and cached access to its data."""

from __future__ import annotations

import re
import threading
from pathlib import Path

from glyphwerk.decomp import build, font, items, maps, texts, trainers

KINDS = {
    "pokeemerald": "pokeemerald (pret)",
    "pokeemerald-expansion": "pokeemerald-expansion (RHH)",
    "pokefirered": "pokefirered (pret)",
    "porymap": "Porymap-Projekt (Art unbekannt)",
}


class NotADecomp(ValueError):
    pass


def detect(root: Path) -> tuple[str, list[str]]:
    """(kind, evidence). Raises :class:`NotADecomp` for folders that are no decomp or Porymap project."""
    root = Path(root)
    ev = []
    mk = ""
    if (root / "Makefile").is_file():
        mk = (root / "Makefile").read_text(encoding="utf-8", errors="replace")
        ev.append("Makefile")
    code, build = "", ""
    for f in ("Makefile", "config.mk"):
        p = root / f
        if not p.is_file():
            continue
        txt = p.read_text(encoding="utf-8", errors="replace")
        # pokefirered sets GAME_CODE := BPR and adds the language letter later, so three letters are enough
        m = re.search(r"^\s*GAME_CODE\s*[:?]?=\s*(BP[A-Z]{1,2})\b", txt, re.M)
        if m and not code:
            code = m.group(1)
            ev.append(f"GAME_CODE {code} ({f})")
        b = re.search(r"^\s*BUILD_NAME\s*[:?]?=\s*(\w+)", txt, re.M)
        if b and not build:
            build = b.group(1)
            ev.append(f"BUILD_NAME {build} ({f})")
    expansion = [p for p in ("include/constants/expansion.h", "include/config/battle.h", "src/data/trainers.party")
                 if (root / p).is_file()]
    if expansion:
        ev += expansion
        return "pokeemerald-expansion", ev
    if code[:3] in ("BPR", "BPG") or build in ("firered", "leafgreen") or "pokefirered" in mk:
        return "pokefirered", ev + (["Makefile nennt pokefirered"] if "pokefirered" in mk else [])
    if code[:3] == "BPE" or build == "emerald" or "pokeemerald" in mk:
        return "pokeemerald", ev + (["Makefile nennt pokeemerald"] if "pokeemerald" in mk else [])
    if (root / "data/maps/map_groups.json").is_file():
        return "porymap", ev + ["data/maps/map_groups.json"]
    raise NotADecomp("kein Decomp-Projekt: weder Makefile mit pokeemerald/pokefirered noch data/maps/map_groups.json")


def _git_branch(root: Path) -> str:
    head = root / ".git" / "HEAD"
    try:
        s = head.read_text(encoding="utf-8").strip()
    except OSError:
        return ""
    return s.rsplit("/", 1)[-1] if s.startswith("ref:") else s[:10]


class DecompProject:
    """One open project. Readers run once and are cached; :meth:`reload` drops the cache after edits on disk."""

    def __init__(self, root: str | Path):
        self.root = Path(root).resolve()
        if not self.root.is_dir():
            raise NotADecomp(f"Ordner nicht gefunden: {self.root}")
        self.kind, self.evidence = detect(self.root)
        self._cache: dict = {}
        self._lock = threading.RLock()
        self.job: build.BuildJob | None = None

    def reload(self) -> None:
        with self._lock:
            self._cache.clear()

    def _get(self, key, fn):
        with self._lock:
            if key not in self._cache:
                self._cache[key] = fn()
            return self._cache[key]

    def items(self) -> dict:
        return self._get("items", lambda: items.read_items(self.root))

    def trainers(self) -> dict:
        return self._get("trainers", lambda: trainers.read_trainers(self.root))

    def maps(self) -> dict:
        return self._get("maps", lambda: maps.read_maps(self.root))

    def map(self, folder: str) -> dict:
        m = maps.read_map(self.root, folder)
        tx = [t for t in self.texts()["texts"] if t["map"] == folder]
        m["texte"] = [{"label": t["label"], "text": t["text"], "sprecher": t["sprecher"], "px": t["px"],
                       "zu_breit": t["zu_breit"]} for t in tx]
        return m

    def texts(self) -> dict:
        def load():
            owners = maps.script_owners(self.root, self.maps()["maps"])
            pf = font.ProjectFont(self.root, self.kind)
            res = texts.read_texts(self.root, owners, pf.width if pf.usable else None)
            res["messung"] = pf.quelle if pf.usable else {"zeichen": "", "breiten": "Glyphwerk (FireRed-Schrift)",
                                                           "fenster_px": texts.BOX_PX}
            return res
        return self._get("texts", load)

    def summary(self) -> dict:
        it, tr, mp, tx = self.items(), self.trainers(), self.maps(), self.texts()
        return {"ordner": str(self.root), "name": self.root.name, "art": self.kind, "art_name": KINDS[self.kind],
                "belege": self.evidence, "branch": _git_branch(self.root),
                "items": {"anzahl": len(it["rows"]), "quelle": it.get("quelle"), "grund": it.get("grund", "")},
                "trainer": {"anzahl": len(tr["rows"]), "quelle": tr.get("quelle"), "format": tr.get("format", ""),
                            "grund": tr.get("grund", "")},
                "karten": {"anzahl": len(mp["maps"]), "fehler": mp["fehler"][:20]},
                "texte": {"anzahl": len(tx["texts"]), "dateien": tx["dateien"],
                          "mit_sprecher": sum(1 for t in tx["texts"] if t["sprecher"]),
                          "zu_breit": sum(1 for t in tx["texts"] if t["zu_breit"]),
                          "knapp": sum(1 for t in tx["texts"] if t["knapp"]),
                          "nicht_messbar": sum(1 for t in tx["texts"] if t["px"] is None),
                          "messung": tx.get("messung", {})},
                "make": build.find_make() or "", "bau": self.job.status(tail=0) if self.job else None}

    def export_texts(self) -> list[dict]:
        """One row per text for the workshop and other tools: label, text, file:line, map, speakers, width."""
        return [{"id": t["label"], "text": t["text"], "quelle": f"{t['datei']}:{t['zeile']}", "karte": t["map"],
                 "art": t["art"], "skripte": t["genutzt_von"],
                 "sprecher": [{k: v for k, v in s.items() if k in ("map", "art", "nr", "gfx")} for s in t["sprecher"]],
                 "px": t["px"], "px_ohne_puffer": t["px_ohne_puffer"], "textfenster": t["textfenster"],
                 "zu_breit": t["zu_breit"], "knapp": t["knapp"]}
                for t in self.texts()["texts"]]

    # ---------------------------------------------------------------- build (only on request)
    def start_build(self, target: str = "", jobs: int = 0, popen=None) -> dict:
        with self._lock:
            if self.job and self.job.running:
                raise ValueError("es läuft schon ein Bau")
            make = build.find_make()
            if not make:
                raise ValueError("make nicht gefunden: MSYS2 oder WSL einrichten oder GLYPHWERK_MAKE auf make.exe setzen")
            self.job = build.BuildJob(self.root, build.command(make, target, jobs))
            if popen is None:
                self.job.start()
            else:
                self.job.start(popen)
            return self.job.status()

    def build_status(self) -> dict | None:
        return self.job.status() if self.job else None

    def stop_build(self) -> None:
        if self.job:
            self.job.stop()
