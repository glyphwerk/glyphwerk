"""Coverage per text category: which kinds of game text a catalog is missing.

A category list (``categories_gen3.json`` ships with the package) names the kinds
of text a Gen-3 game has: name tables, descriptions, dialogue and menus. Catalog
entries carry their kind in the optional ``category`` field::

    {"id": "dex.0001", "source": "...", "target": "...", "category": "pokedex_entries"}

``coverage_by_category`` counts entries per category and gives each one a status:

* ``missing``: the catalog has no entry of this category
* ``incomplete``: some entries are untranslated, or fewer entries than expected
* ``complete``: every expected entry is in the catalog and translated

Expected counts are optional. They come from a JSON object
``{"category": count}`` or from a reference catalog (for example the
source-language extraction), so a missing table shows up even if no entry of it
was ever extracted. Entries with a category that is not in the list are
reported as ``unlisted``; entries without a category as ``uncategorized``.
"""
from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

DEFAULT_CATEGORIES = Path(__file__).resolve().parent / "categories_gen3.json"
STATUSES = ("missing", "incomplete", "complete")


def validate_categories(data: dict) -> dict:
    if data.get("schema_version") != 1:
        raise ValueError(f"Unsupported categories schema_version: {data.get('schema_version')!r}")
    groups, games = data.get("groups", {}), data.get("games", {})
    if not isinstance(groups, dict) or not isinstance(games, dict):
        raise ValueError("Category list needs 'groups' and 'games' objects")
    items = data.get("categories")
    if not isinstance(items, list) or not items:
        raise ValueError("Category list needs a non-empty 'categories' list")
    seen: set[str] = set()
    for item in items:
        key = item.get("id")
        if not isinstance(key, str) or not key:
            raise ValueError(f"Category without id: {item!r}")
        names = [key] + list(item.get("aliases", []))
        for name in names:
            if not isinstance(name, str) or not name:
                raise ValueError(f"{key}: aliases must be non-empty strings")
            if name in seen:
                raise ValueError(f"Duplicate category id or alias: {name}")
            seen.add(name)
        if item.get("group") not in groups:
            raise ValueError(f"{key}: unknown group {item.get('group')!r}")
        tags = item.get("games")
        if not isinstance(tags, list) or not tags or any(tag not in games for tag in tags):
            raise ValueError(f"{key}: games must be a non-empty list of {sorted(games)}")
    return data


def load_categories(path: str | Path | None = None) -> dict:
    return validate_categories(json.loads(Path(path or DEFAULT_CATEGORIES).read_text(encoding="utf-8")))


def expected_counts(data: dict) -> dict[str, int]:
    """Expected entries per category from ``{"category": count}``, ``{"counts": {...}}`` or a reference catalog.

    A reference catalog is recognized by its ``entries`` list, so a category that happens to be
    called ``entries`` or ``counts`` still works in a plain counts object.
    """
    if isinstance(data.get("entries"), list):
        return dict(Counter(entry["category"] for entry in data["entries"] if entry.get("category")))
    counts = data["counts"] if isinstance(data.get("counts"), dict) else data
    for key, value in counts.items():
        if type(value) is not int or value < 0:
            raise ValueError(f"Expected count for {key!r} must be a non-negative integer")
    return dict(counts)


def coverage_by_category(catalog: dict, categories: dict, *, game: str | None = None,
                         expected: dict[str, int] | None = None) -> dict:
    """Per-category entries, translations and status; see the module docstring."""
    validate_categories(categories)
    if game is not None and game not in categories["games"]:
        raise ValueError(f"Unknown game {game!r}; choose one of {sorted(categories['games'])}")
    canonical = {}
    for item in categories["categories"]:
        for name in [item["id"]] + list(item.get("aliases", [])):
            canonical[name] = item["id"]
    merged: Counter = Counter()
    for key, value in (expected or {}).items():
        merged[canonical.get(key, key)] += value  # an alias and its category add up
    expected = dict(merged)

    counts: dict[str, Counter] = {}
    unlisted: Counter = Counter()
    uncategorized = 0
    for entry in catalog["entries"]:
        raw = entry.get("category")
        if not raw:
            uncategorized += 1
            continue
        if raw not in canonical:
            unlisted[raw] += 1
            continue
        row = counts.setdefault(canonical[raw], Counter())
        translated = bool(entry.get("target"))
        row["entries"] += 1
        row["translated"] += int(translated)
        row["ai_drafts"] += int(translated and entry.get("review") == "ai")

    rows = []
    for item in categories["categories"]:
        if game is not None and game not in item["games"]:
            continue
        row = counts.get(item["id"], Counter())
        want = expected.get(item["id"])
        base = max(row["entries"], want or 0)
        if row["entries"] == 0:
            status = "missing"
        elif row["translated"] < row["entries"] or (want is not None and row["entries"] < want):
            status = "incomplete"
        else:
            status = "complete"
        rows.append({
            "id": item["id"], "group": item["group"], "status": status,
            "entries": row["entries"], "expected": want, "translated": row["translated"],
            "ai_drafts": row["ai_drafts"],
            "percent": round(100 * row["translated"] / base, 2) if base else 0.0,
        })
    listed = {row["id"] for row in rows}
    summary = Counter(row["status"] for row in rows)
    return {
        "categories_name": categories.get("name", ""),
        "game": game,
        "summary": {"categories": len(rows), **{status: summary[status] for status in STATUSES},
                    "uncategorized_entries": uncategorized, "unlisted_entries": sum(unlisted.values())},
        "categories": rows,
        "unlisted": [{"category": name, "entries": n} for name, n in sorted(unlisted.items())],
        "expected_without_category": sorted(key for key in expected if key not in listed),
    }


def _cell(value: object) -> str:
    return str(value).replace("\\", "\\\\").replace("|", "\\|").replace("\n", " ")


def render_markdown(report: dict) -> str:
    """A table for job summaries and pull requests; ids from custom lists are escaped."""
    s = report["summary"]
    lines = [f"Categories: {s['categories']} | complete {s['complete']} | incomplete {s['incomplete']} | "
             f"missing {s['missing']} | uncategorized entries {s['uncategorized_entries']}", "",
             "| Category | Group | Status | Entries | Expected | Translated | AI drafts | % |",
             "|---|---|---|---|---|---|---|---|"]
    for row in report["categories"]:
        lines.append(f"| {_cell(row['id'])} | {_cell(row['group'])} | {row['status']} | {row['entries']} | "
                     f"{'' if row['expected'] is None else row['expected']} | {row['translated']} | "
                     f"{row['ai_drafts']} | {row['percent']} |")
    for row in report["unlisted"]:
        lines.append(f"| {_cell(row['category'])} | (not in list) | unlisted | {row['entries']} |  |  |  |  |")
    return "\n".join(lines) + "\n"
