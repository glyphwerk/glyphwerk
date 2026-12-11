"""Items of a decomp project: ``src/data/items.h`` (pokeemerald, pokeemerald-expansion) or ``src/data/items.json``
(pokefirered, older pokeemerald). Descriptions given by name (``.description = sPotionDesc``) are looked up in
``items.h`` itself and in ``src/data/text/item_descriptions.h``."""

from __future__ import annotations

import json
from pathlib import Path

from glyphwerk.decomp import cparse

DESC_FILES = ("src/data/items.h", "src/data/text/item_descriptions.h", "src/data/item_descriptions.h")


def _row(index: int, key: str, name, price, desc, pocket, source: str, line: int, extra: dict) -> dict:
    return {"index": index, "id": key, "name": name if isinstance(name, str) else "",
            "name_quelle": "" if isinstance(name, str) else str(name or ""),
            "price": price if isinstance(price, int) else None,
            "price_ausdruck": "" if isinstance(price, int) or price is None else str(price),
            "description": desc if isinstance(desc, str) else "", "pocket": pocket or "",
            "datei": source, "zeile": line, "felder": extra}


def read_items(root: Path) -> dict:
    """{"quelle": file, "rows": [...]} or {"quelle": None, "grund": ...}."""
    h = root / "src/data/items.h"
    j = root / "src/data/items.json"
    if h.is_file():
        return _from_c(root, h)
    if j.is_file():
        return _from_json(root, j)
    return {"quelle": None, "grund": "weder src/data/items.h noch src/data/items.json", "rows": []}


def _descriptions(root: Path) -> dict[str, str]:
    out = {}
    for rel in DESC_FILES:
        p = root / rel
        if p.is_file():
            src = cparse.clean(p.read_text(encoding="utf-8", errors="replace"))
            out.update({k: v[0] for k, v in cparse.string_decls(src).items()})
    return out


def _from_c(root: Path, path: Path) -> dict:
    src = cparse.clean(path.read_text(encoding="utf-8", errors="replace"))
    arrays = cparse.array_blocks(src, r"g\w*Item\w*")
    if not arrays:
        return {"quelle": path.relative_to(root).as_posix(), "grund": "keine Item-Tabelle (gItems/gItemsInfo) gefunden",
                "rows": []}
    name, (start, end, _line) = max(arrays.items(), key=lambda kv: kv[1][1] - kv[1][0])
    descs = _descriptions(root)
    rows = []
    for i, e in enumerate(cparse.designated(src, start, end)):
        d = e.get("description")
        if isinstance(d, str) and d in descs:
            d = descs[d]
        elif isinstance(d, str) and not cparse.string_value(e.raw("description")):
            d = ""     # an identifier we could not resolve
        rows.append(_row(i, e.key, e.get("name"), e.get("price"), d, e.raw("pocket"),
                         path.relative_to(root).as_posix(), e.line,
                         {k: v for k, v in e.fields.items() if k not in ("name", "price", "description", "pocket")}))
    return {"quelle": path.relative_to(root).as_posix(), "tabelle": name, "rows": rows}


def _from_json(root: Path, path: Path) -> dict:
    data = json.loads(path.read_text(encoding="utf-8"))
    items = data.get("items", data if isinstance(data, list) else [])
    rows = []
    for i, it in enumerate(items):
        rows.append(_row(i, it.get("itemId", str(i)), it.get("english", it.get("name", "")), it.get("price"),
                         it.get("description_english", it.get("description", "")), it.get("pocket", ""),
                         path.relative_to(root).as_posix(), 0,
                         {k: v for k, v in it.items()
                          if k not in ("english", "name", "itemId", "price", "description_english", "description",
                                       "pocket")}))
    return {"quelle": path.relative_to(root).as_posix(), "tabelle": "items", "rows": rows}
