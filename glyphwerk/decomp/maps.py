"""Maps of a decomp project in Porymap's layout: ``data/maps/map_groups.json``, ``data/maps/<Name>/map.json`` and
``data/layouts/layouts.json`` (for the size)."""

from __future__ import annotations

import json
from pathlib import Path


def _load(p: Path):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def read_maps(root: Path) -> dict:
    """{"maps": [summary ...], "fehler": [...]} in group order; folders that no group lists come last."""
    base = root / "data/maps"
    groups = _load(base / "map_groups.json")
    if not isinstance(groups, dict):
        return {"maps": [], "fehler": ["data/maps/map_groups.json fehlt oder ist kein JSON"]}
    layouts = {}
    lj = _load(root / "data/layouts/layouts.json")
    for lay in (lj or {}).get("layouts", []) if isinstance(lj, dict) else []:
        if isinstance(lay, dict) and lay.get("id"):
            layouts[lay["id"]] = lay
    order = groups.get("group_order") or [k for k in groups if k != "group_order"]
    seen, out, errors = set(), [], []
    for g, gname in enumerate(order):
        for n, folder in enumerate(groups.get(gname, [])):
            seen.add(folder)
            out.append(_summary(base, folder, g, n, gname, layouts, errors))
    for d in sorted(p.name for p in base.iterdir() if p.is_dir() and (p / "map.json").is_file()) if base.is_dir() else []:
        if d not in seen:
            out.append(_summary(base, d, None, None, "", layouts, errors))
    return {"maps": [m for m in out if m], "fehler": errors}


def _summary(base: Path, folder: str, g, n, gname: str, layouts: dict, errors: list) -> dict | None:
    m = _load(base / folder / "map.json")
    if not isinstance(m, dict):
        errors.append(f"data/maps/{folder}/map.json nicht lesbar")
        return None
    lay = layouts.get(m.get("layout", ""), {})
    return {"folder": folder, "id": m.get("id", ""), "name": m.get("name", folder), "group": g, "num": n,
            "gruppe": gname, "layout": m.get("layout", ""), "width": lay.get("width"), "height": lay.get("height"),
            "mapsec": m.get("region_map_section", ""), "music": m.get("music", ""), "typ": m.get("map_type", ""),
            "objects": len(m.get("object_events") or []), "warps": len(m.get("warp_events") or []),
            "coords": len(m.get("coord_events") or []), "bgs": len(m.get("bg_events") or []),
            "connections": [{"map": c.get("map"), "direction": c.get("direction"), "offset": c.get("offset")}
                            for c in (m.get("connections") or []) if isinstance(c, dict)]}


def read_map(root: Path, folder: str) -> dict:
    """Everything of one map: events with their scripts, as written in map.json."""
    if not folder or "/" in folder or "\\" in folder or folder.startswith("."):
        raise FileNotFoundError("ungültiger Kartenordner")
    m = _load(root / "data/maps" / folder / "map.json")
    if not isinstance(m, dict):
        raise FileNotFoundError(f"data/maps/{folder}/map.json nicht lesbar")

    def ev(key):
        return [dict(e, nr=i + 1) for i, e in enumerate(m.get(key) or []) if isinstance(e, dict)]
    return {"folder": folder, "id": m.get("id", ""), "name": m.get("name", folder), "layout": m.get("layout", ""),
            "mapsec": m.get("region_map_section", ""), "music": m.get("music", ""), "weather": m.get("weather", ""),
            "objects": ev("object_events"), "warps": ev("warp_events"), "coords": ev("coord_events"),
            "bgs": ev("bg_events"), "connections": m.get("connections") or []}


def script_owners(root: Path, maps: list[dict]) -> dict[str, list[dict]]:
    """Script label -> the map events that run it (person, sign, trigger), with the person's graphics id.
    This is what tells who says a text."""
    out: dict[str, list[dict]] = {}
    for s in maps:
        try:
            m = read_map(root, s["folder"])
        except FileNotFoundError:
            continue
        for o in m["objects"]:
            if o.get("script") and o["script"] != "0x0":
                out.setdefault(o["script"], []).append(
                    {"map": s["folder"], "art": "Figur", "nr": o["nr"], "gfx": o.get("graphics_id", ""),
                     "x": o.get("x"), "y": o.get("y"), "trainer": o.get("trainer_type", "") not in ("", "TRAINER_TYPE_NONE", 0)})
        for b in m["bgs"]:
            if b.get("script"):
                out.setdefault(b["script"], []).append({"map": s["folder"], "art": "Schild", "nr": b["nr"],
                                                        "x": b.get("x"), "y": b.get("y")})
        for c in m["coords"]:
            if c.get("script"):
                out.setdefault(c["script"], []).append({"map": s["folder"], "art": "Auslöser", "nr": c["nr"],
                                                        "x": c.get("x"), "y": c.get("y")})
    return out
