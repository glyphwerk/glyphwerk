"""Official names from PokeAPI's data, kept in a local cache, for consistency checks.

PokeAPI publishes its whole database as CSV files in its GitHub repository; we read four of them
(species, moves, items, abilities) once, keep them under ``~/.glyphwerk/pokeapi``, and work offline afterwards.
Language ids: 9 = English, 6 = German, 5 = French, 8 = Italian, 7 = Spanish, 1 = Japanese (kana).

The check compares a name list from the ROM with the official names of one language:
``offiziell`` (exactly an official name), ``abgekuerzt`` (an official name cut to the game's field length),
``englisch`` (the English name although the target language has its own), ``fremd`` (neither; often a hack's own
name or a typo).
"""

from __future__ import annotations

import csv
import io
import json
import urllib.request
from pathlib import Path

BASE = "https://raw.githubusercontent.com/PokeAPI/pokeapi/master/data/v2/csv/"
FILES = {"species": ("pokemon_species_names.csv", "pokemon_species_id"), "moves": ("move_names.csv", "move_id"),
         "items": ("item_names.csv", "item_id"), "abilities": ("ability_names.csv", "ability_id")}
LANG = {"en": 9, "de": 6, "fr": 5, "it": 8, "es": 7, "ja": 1}
FIELD_LEN = {"species": 10, "moves": 12, "items": 13, "abilities": 12}


def cache_dir() -> Path:
    from glyphwerk.desk.hackprofile import home
    return home() / "pokeapi"


def fetch(kind: str, timeout: float = 30) -> Path:
    name, _ = FILES[kind]
    path = cache_dir() / name
    if path.exists() and path.stat().st_size > 1000:
        return path
    path.parent.mkdir(parents=True, exist_ok=True)
    req = urllib.request.Request(BASE + name, headers={"User-Agent": "glyphwerk-desk"})
    with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310 - fixed https URL
        data = r.read(20 * 1024 * 1024)
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes(data)
    tmp.replace(path)
    return path


def names(kind: str) -> dict[int, dict[int, str]]:
    """{object id: {language id: name}}"""
    fname, idcol = FILES[kind]
    path = cache_dir() / fname
    if not path.exists():
        raise FileNotFoundError(f"PokeAPI-Daten fehlen ({fname}); erst laden")
    out: dict[int, dict[int, str]] = {}
    with path.open(encoding="utf-8", newline="") as fh:
        for row in csv.DictReader(fh):
            out.setdefault(int(row[idcol]), {})[int(row["local_language_id"])] = row["name"]
    return out


def status() -> dict:
    d = cache_dir()
    return {k: (d / f).exists() for k, (f, _) in FILES.items()}


def _norm(s: str) -> str:
    return s.replace("’", "'").replace("é", "e").replace("É", "E").casefold().strip()


def check(kind: str, rom_names: list[str], lang: str = "de") -> dict:
    table = names(kind)
    lid, en = LANG[lang], LANG["en"]
    official = {_norm(v[lid]): v[lid] for v in table.values() if lid in v}
    english = {_norm(v[en]): v.get(lid) for v in table.values() if en in v}
    limit = FIELD_LEN.get(kind, 12)
    rows, counts = [], {"offiziell": 0, "abgekuerzt": 0, "englisch": 0, "fremd": 0, "leer": 0}
    for i, raw in enumerate(rom_names):
        n = raw.strip()
        if not n or n in ("?", "-", "??????????"):
            counts["leer"] += 1
            continue
        k = _norm(n)
        if k in official:
            counts["offiziell"] += 1
            continue
        cut = [v for kk, v in official.items() if len(n) >= limit - 1 and kk.startswith(k.rstrip("."))]
        if cut:
            counts["abgekuerzt"] += 1
            rows.append({"index": i, "rom": n, "art": "abgekuerzt", "offiziell": cut[0]})
            continue
        if k in english and english[k] and _norm(english[k]) != k:
            counts["englisch"] += 1
            rows.append({"index": i, "rom": n, "art": "englisch", "offiziell": english[k]})
            continue
        counts["fremd"] += 1
        rows.append({"index": i, "rom": n, "art": "fremd", "offiziell": ""})
    return {"kind": kind, "lang": lang, "counts": counts, "rows": rows}


def export_glossary(lang: str = "de") -> str:
    """A CSV glossary en;target for all four kinds, for the translation pipeline."""
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";")
    w.writerow(["art", "id", "en", lang])
    for kind in FILES:
        try:
            table = names(kind)
        except FileNotFoundError:
            continue
        for oid, v in sorted(table.items()):
            if LANG["en"] in v and LANG[lang] in v:
                w.writerow([kind, oid, v[LANG["en"]], v[LANG[lang]]])
    return buf.getvalue()


if __name__ == "__main__":
    for k in FILES:
        print(k, fetch(k))
    print(json.dumps(status()))
