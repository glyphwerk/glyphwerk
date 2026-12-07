"""Official Pokédex texts from PokeAPI, chosen to fit the game's Pokédex window.

Input is a translation catalog whose entries hold Pokédex texts in the source language
(``source``), for example from ``glyphwerk extract``. No ROM is needed. For every entry:

1. **Match.** The source text is normalised (letters and digits only, case folded) and looked
   up in the PokeAPI flavor texts of the source language. This gives the species and the game
   versions that use exactly this text. An entry may carry ``species`` (National Pokédex number)
   to restrict the match; several species without it make the entry ``ambiguous``.
2. **Choose.** Candidates are the target-language flavor texts of that species. The version the
   source text comes from goes first (newest first if the text is shared by several versions),
   then every other version, newest first. Versions in ``never_source`` and texts with defect
   patterns (a capital letter inside a word, no space after a full stop or comma) are skipped.
3. **Repair**, recorded per entry: characters the game font lacks are replaced only when the
   replacement keeps the wording (``„…“`` become ``\\qo``/``\\qc``, dashes become ``-``, soft
   hyphens and line-break hyphens are removed, ``POKéMON`` becomes ``Pokémon``, names that old
   games wrote in capitals are written normally: ``GEOROK`` becomes ``Georok``).
4. **Fit.** The text must encode and wrap into the profile window (``wrap_balanced``: line
   width in pixels from the font metrics, line count), optionally within ``max_bytes``.
5. **Never shorten silently.** If no version fits, the entry gets status ``needs_shortening``,
   an empty target and the shortest official candidate with its overflow. A shortened text
   written later must carry ``shortened: true`` and a ``reviewed_by`` entry; ``check`` enforces it.

PokeAPI data comes either from the CSV export (``data/v2/csv`` of github.com/PokeAPI/pokeapi;
offline, the default) or from the REST API (``online``; one cached file per species). The
result records where the texts came from (files and SHA-256, or URL and fetch date). Glyphwerk
ships no game text; tests use invented data.
"""
from __future__ import annotations

import csv
import datetime as _dt
import hashlib
import json
import re
import time
import unicodedata
import urllib.request
from collections import Counter, defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from glyphwerk.codec.pcs import encode
from glyphwerk.codec.width import FontWidths, _get_default_fonts
from glyphwerk.porter.dex_wrap import wrap_balanced

API = "https://pokeapi.co/api/v2"
FLAVOR_FILE, VERSIONS_FILE = "pokemon_species_flavor_text.csv", "versions.csv"
GROUPS_FILE, LANGUAGES_FILE = "version_groups.csv", "languages.csv"
# PokeAPI language ids, used only when languages.csv is not in the CSV folder.
LANGUAGE_IDS = {"ja-Hrkt": 1, "roomaji": 2, "ko": 3, "zh-Hant": 4, "fr": 5, "de": 6, "es": 7, "it": 8,
                "en": 9, "cs": 10, "ja": 11, "zh-Hans": 12, "pt-BR": 13}
# German Gold/Silver/Crystal texts in PokeAPI lost spaces at old line breaks ("seinemRücken").
DEFAULT_NEVER_SOURCE = {"de": ("gold", "silver", "crystal")}
STATUSES = ("same_version", "other_version", "needs_shortening", "missing_glyphs", "ambiguous",
            "no_match", "no_target_text")
DEFECTS = {
    "capital-inside-word": re.compile(r"[a-zäöüßàáâèéêìíîòóôùúû][A-ZÄÖÜ]"),
    "no-space-after-punctuation": re.compile(r"[.,!?;:][A-Za-zÄÖÜäöüß]"),
}
_CODES = re.compile(r"\\[nlp]")
# every Glyphwerk notation code, for matching only: \n \l \p \qo \qc, [#..] raw bytes, {NAME} placeholders
_NOTATION = re.compile(r"\\(?:q[oc]|[nlp])|\[#[0-9A-Fa-f]+\]|\{[A-Z0-9_]+\}")


@dataclass
class FlavorSource:
    """Flavor texts by species: ``{species: [(version, language, text), ...]}``."""
    texts: dict[int, list[tuple[str, str, str]]]
    version_rank: dict[str, int]                # higher = newer
    provenance: dict = field(default_factory=dict)


# --- sources -----------------------------------------------------------------

def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_csv(csv_dir: str | Path, *, languages: tuple[str, ...] = ("en", "de"), pin: dict | None = None) -> FlavorSource:
    """Read the PokeAPI CSV export. With ``pin`` (``{"files": {name: sha256}}``) a different snapshot is refused."""
    folder = Path(csv_dir)
    for name in (FLAVOR_FILE, VERSIONS_FILE):
        if not (folder / name).is_file():
            raise ValueError(f"{name} is missing in {folder}")
    hashes = {p.name: _sha256(p) for p in sorted(folder.iterdir())
              if p.name in (FLAVOR_FILE, VERSIONS_FILE, GROUPS_FILE, LANGUAGES_FILE)}
    if pin is not None:
        diff = [n for n, h in pin.get("files", {}).items() if hashes.get(n) != h]
        diff += [n for n in hashes if n not in pin.get("files", {})]
        if diff:
            raise ValueError("PokeAPI CSV snapshot differs from the pin: " + ", ".join(sorted(diff)))
    lang_ids = dict(LANGUAGE_IDS)
    if (folder / LANGUAGES_FILE).is_file():
        with (folder / LANGUAGES_FILE).open(encoding="utf-8", newline="") as handle:
            lang_ids = {row["identifier"]: int(row["id"]) for row in csv.DictReader(handle)}
    wanted = {lang_ids[code]: code for code in languages if code in lang_ids}
    if len(wanted) != len(set(languages)):
        raise ValueError(f"Unknown language code in {languages}")
    versions, group_of = {}, {}
    with (folder / VERSIONS_FILE).open(encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            versions[int(row["id"])] = row["identifier"]
            group_of[row["identifier"]] = int(row["version_group_id"])
    group_order = {}
    if (folder / GROUPS_FILE).is_file():
        with (folder / GROUPS_FILE).open(encoding="utf-8", newline="") as handle:
            group_order = {int(row["id"]): int(row["order"]) for row in csv.DictReader(handle)}
    rank = {name: (group_order.get(group_of[name], group_of[name]), vid) for vid, name in versions.items()}
    order = {name: i for i, name in enumerate(sorted(rank, key=rank.get))}
    texts: dict[int, list[tuple[str, str, str]]] = defaultdict(list)
    with (folder / FLAVOR_FILE).open(encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            lang = wanted.get(int(row["language_id"]))
            if lang:
                texts[int(row["species_id"])].append((versions[int(row["version_id"])], lang, row["flavor_text"]))
    return FlavorSource(dict(texts), order, {
        "kind": "csv", "files": hashes, "pinned": pin is not None,
        "version_order": "version_groups.csv order" if group_order else "version_group_id (no version_groups.csv)",
        "languages": "languages.csv" if (folder / LANGUAGES_FILE).is_file() else "built-in PokeAPI ids"})


def _default_fetch(url: str) -> bytes:
    from glyphwerk import __version__
    req = urllib.request.Request(url, headers={"User-Agent": f"glyphwerk/{__version__}"})
    with urllib.request.urlopen(req, timeout=30) as resp:   # noqa: S310 (fixed https host)
        return resp.read()


def load_online(cache_dir: str | Path, *, languages: tuple[str, ...] = ("en", "de"),
                fetch: Callable[[str], bytes] | None = None, delay: float = 0.2,
                species: list[int] | None = None) -> FlavorSource:
    """Read flavor texts from the PokeAPI REST API, one cached JSON file per species.

    Cached files are reused; only missing species are fetched, one after another with ``delay``
    seconds between requests. ``fetch`` can be replaced (tests use a fake, CI has no network).
    """
    get = fetch or _default_fetch
    cache = Path(cache_dir)
    (cache / "pokemon-species").mkdir(parents=True, exist_ok=True)
    fetched = 0

    def cached(rel: str, url: str) -> dict:
        nonlocal fetched
        path = cache / rel
        if not path.is_file():
            if fetched and delay:
                time.sleep(delay)
            data = get(url)
            json.loads(data)                      # refuse to cache anything that is not JSON
            path.write_bytes(data)
            fetched += 1
        return json.loads(path.read_text(encoding="utf-8"))

    listing = cached("version-list.json", f"{API}/version?limit=1000")
    versions = {int(v["url"].rstrip("/").rsplit("/", 1)[1]): v["name"] for v in listing["results"]}
    order = {name: i for i, name in enumerate(versions[k] for k in sorted(versions))}
    if species is None:
        spl = cached("species-list.json", f"{API}/pokemon-species?limit=100000")
        species = sorted(int(s["url"].rstrip("/").rsplit("/", 1)[1]) for s in spl["results"])
    texts: dict[int, list[tuple[str, str, str]]] = {}
    for nr in species:
        data = cached(f"pokemon-species/{nr}.json", f"{API}/pokemon-species/{nr}/")
        rows = [(e["version"]["name"], e["language"]["name"], e["flavor_text"])
                for e in data.get("flavor_text_entries", []) if e["language"]["name"] in languages]
        if rows:
            texts[nr] = rows
    return FlavorSource(texts, order, {
        "kind": "online", "url": API, "cache": cache.name, "fetched_now": fetched,
        "species": len(texts), "date": _dt.date.today().isoformat(), "version_order": "PokeAPI version id"})


# --- text helpers -------------------------------------------------------------

# Invisible characters. Written as escapes on purpose: the repository forbids them raw
# (tests/test_no_hidden_unicode.py), and a catalog must never carry them either.
SOFT_HYPHEN = "\u00ad"  # optional break point in long words; the wrapper breaks lines itself, so it is removed
SPACE_LIKE = frozenset("\u00a0\u2007\u202f")  # no-break spaces: written as a normal space
_HIDDEN_EXTRA = frozenset("\u2028\u2029\u0085\u034f\u115f\u1160\u3164\uffa0")


def hidden_characters(text: str) -> list[str]:
    """``U+XXXX`` for every invisible character in ``text`` (format characters, soft hyphen, odd spaces)."""
    return [f"U+{ord(ch):04X}" for ch in text
            if ch in SPACE_LIKE or ch in _HIDDEN_EXTRA or unicodedata.category(ch) == "Cf"]


def match_key(text: str) -> str:
    """Normalised form for matching: no control codes, case folded, letters and digits only."""
    text = _NOTATION.sub(" ", text).replace("POKéMON", "Pokémon").replace("\u00ad", "")
    return re.sub(r"[\W_]", "", text.casefold())


# Words after a hyphen that mark a suspended compound ("Ein- und Ausgang"); there the hyphen stays.
SUSPENDED = {"de": ("und", "oder", "bis", "bzw", "sowie", "als", "noch", "wie", "statt")}
# All-caps words that stay all caps (abbreviations); every other word of 3+ capitals is a name
# written in capitals by old games ("GEOROK" -> "Georok", "GEOROKs" -> "Georoks").
KEEP_CAPS = ("UFO", "DNA", "DNS", "KP", "AP", "TM", "VM", "VMs", "TMs", "PKMN", "LKW", "LKWs", "PC", "PCs")
_CAPS = re.compile(r"\b([A-ZÄÖÜ][A-ZÄÖÜ]{2,})(s?)\b")


def repair(text: str, language: str = "de") -> tuple[str, list[str]]:
    """Make a PokeAPI flavor text printable without changing its wording. Returns (text, repairs)."""
    done = []
    out = re.sub(r"(\w)[-\u00ad]\s*[\n\f]\s*(?=[a-zäöüß])", r"\1", text)
    keep = SUSPENDED.get(language)
    if keep is not None:
        # the line break became a space in older exports: "Ge- burt" -> "Geburt", "Ein- und Aus-" stays
        suspended = "|".join(keep)
        out = re.sub(rf"(\w)- (?!(?:{suspended})\b)(?=[a-zäöüß])", r"\1", out)
    if out != text:
        done.append("line-break-hyphen")
    if SOFT_HYPHEN in out:
        done.append("soft-hyphen")
    if any(ch in SPACE_LIKE for ch in out):
        done.append("no-break-space")
    out = "".join(" " if ch in SPACE_LIKE else ch for ch in out.replace(SOFT_HYPHEN, ""))
    if hidden_characters(out):
        done.append("hidden-character")
        out = "".join(ch for ch in out if not hidden_characters(ch))
    out = re.sub(r"\s+", " ", out).strip()
    if "POKéMON" in out:
        out = out.replace("POKéMON", "Pokémon")
        done.append("POKéMON")
    capped = _CAPS.sub(lambda m: m.group(0) if m.group(0) in KEEP_CAPS or m.group(1) in KEEP_CAPS
                       else m.group(1)[0] + m.group(1)[1:].lower() + m.group(2), out)
    if capped != out:
        out = capped
        done.append("caps-word")
    for bad, good in (("–", "-"), ("—", "-"), ("‐", "-")):
        if bad in out and encode(bad)[1]:
            out = out.replace(bad, good)
            done.append(f"{bad}->{good}")
    if "„" in out and encode("„")[1]:
        res, opened = [], False
        for ch in out:
            if ch == "„" and not opened:
                res.append("\\qo")
                opened = True
            elif ch in "“”" and opened:
                res.append("\\qc")
                opened = False
            else:
                res.append(ch)
        out = "".join(res)
        done.append("„“->\\qo\\qc")
    return out, done


def defects(text: str) -> list[str]:
    plain = _CODES.sub(" ", text).replace("\\qo", " ").replace("\\qc", " ")
    return [name for name, pattern in DEFECTS.items() if pattern.search(plain)]


@dataclass(frozen=True)
class Window:
    max_line_px: int
    max_lines: int


def fit(text: str, window: Window, *, fonts: FontWidths | None = None, max_bytes: int | None = None) -> dict:
    """Encode and wrap ``text`` for ``window``. Returns status ``fits``, ``too_long`` or ``missing_glyphs``."""
    raw, bad = encode(text)
    if bad:
        return {"status": "missing_glyphs", "missing": sorted(set(bad))}
    res = wrap_balanced(text, max_line_px=window.max_line_px, max_lines=window.max_lines, fonts=fonts)
    if res.ok:
        size = len(encode(res.text)[0]) + 1
        if max_bytes is not None and size > max_bytes:
            return {"status": "too_long", "bytes": size, "line_widths": res.line_widths}
        return {"status": "fits", "text": res.text, "line_widths": res.line_widths, "bytes": size}
    fw = fonts or _get_default_fonts()
    return {"status": "too_long", "single_line_px": fw.measure_bytes(raw, expand_buffers=False)[0]}


# --- selection ----------------------------------------------------------------

def build_index(source: FlavorSource, language: str) -> dict[str, set[tuple[int, str]]]:
    index: dict[str, set[tuple[int, str]]] = defaultdict(set)
    for species, rows in source.texts.items():
        for version, lang, text in rows:
            if lang == language:
                index[match_key(text)].add((species, version))
    return index


def choose(catalog: dict, source: FlavorSource, *, source_language: str, target_language: str, window: Window,
           never_source: tuple[str, ...] = (), fonts: FontWidths | None = None, overwrite: bool = False) -> tuple[dict, dict]:
    """Fill ``target`` of every entry with the best fitting official text. Returns (new catalog, report)."""
    index = build_index(source, source_language)
    out = json.loads(json.dumps(catalog))
    counts, used_versions, repairs_seen = Counter(), Counter(), Counter()
    for entry in out["entries"]:
        if entry.get("target") and not overwrite:
            counts["kept_existing"] += 1
            continue
        hits = index.get(match_key(entry.get("source", "")), set())
        if entry.get("species") is not None:
            hits = {h for h in hits if h[0] == int(entry["species"])}
        species = {s for s, _ in hits}
        info: dict = {}
        if not hits:
            info["status"] = "no_match"
        elif len(species) > 1:
            info = {"status": "ambiguous", "species": sorted(species)}
        else:
            sp = species.pop()
            same = {v for _, v in hits}
            rank = source.version_rank
            targets = [(v, t) for v, lang, t in source.texts.get(sp, []) if lang == target_language and v not in never_source]
            ordered = sorted(targets, key=lambda vt: (vt[0] not in same, -rank.get(vt[0], -1)))
            info = {"species": sp, "source_versions": sorted(same, key=lambda v: -rank.get(v, -1))}
            tried, shortest = [], None
            for version, raw_text in ordered:
                text, fixes = repair(raw_text, target_language)
                bad = defects(text)
                if bad:
                    tried.append({"version": version, "result": "defect:" + ",".join(bad)})
                    continue
                res = fit(text, window, fonts=fonts, max_bytes=entry.get("max_bytes") if entry.get("placement") != "relocate" else None)
                tried.append({"version": version, "result": res["status"]})
                if res["status"] == "fits":
                    entry["target"] = res["text"]
                    info.update(status="same_version" if version in same else "other_version", version=version,
                                repairs=fixes, line_widths=res["line_widths"], bytes=res["bytes"],
                                skipped=tried[:-1])
                    used_versions[version] += 1
                    repairs_seen.update(fixes)
                    break
                if res["status"] == "too_long" and (shortest is None or len(text) < len(shortest["text"])):
                    shortest = {"version": version, "text": text, **{k: v for k, v in res.items() if k != "status"}}
            else:
                if not targets:
                    info["status"] = "no_target_text"
                elif shortest is not None:
                    info.update(status="needs_shortening", shortest=shortest)
                else:
                    info["status"] = "missing_glyphs"
                info["tried"] = tried
        entry["dex_official"] = info
        counts[info["status"]] += 1
    report = {"entries": len(out["entries"]), "counts": {s: counts.get(s, 0) for s in STATUSES},
              "kept_existing": counts.get("kept_existing", 0),
              "official_fit": counts.get("same_version", 0) + counts.get("other_version", 0),
              "versions": dict(used_versions.most_common()), "repairs": dict(repairs_seen.most_common()),
              "window": {"max_line_px": window.max_line_px, "max_lines": window.max_lines},
              "never_source": list(never_source), "source_language": source_language,
              "target_language": target_language, "pokeapi": source.provenance}
    return out, report


def report_markdown(report: dict) -> str:
    c = report["counts"]
    matched = report["entries"] - c["no_match"] - report["kept_existing"]
    lines = [
        "# Pokédex official texts", "",
        f"Window: {report['window']['max_line_px']} px, {report['window']['max_lines']} lines. "
        f"Languages: {report['source_language']} -> {report['target_language']}. "
        f"Never used as source: {', '.join(report['never_source']) or 'none'}.", "",
        "| Result | Entries |", "| --- | ---: |",
        f"| entries | {report['entries']} |",
        f"| matched in PokeAPI | {matched} |",
        f"| **official text of the same version fits 1:1** | **{c['same_version']}** |",
        f"| official text of another version fits | {c['other_version']} |",
        f"| needs shortening (marked, target left empty) | {c['needs_shortening']} |",
        f"| missing glyphs | {c['missing_glyphs']} |",
        f"| ambiguous species | {c['ambiguous']} |",
        f"| no target-language text | {c['no_target_text']} |",
        f"| no match (game-specific text) | {c['no_match']} |",
        f"| kept existing target | {report['kept_existing']} |", "",
        "Versions used: " + (", ".join(f"{v} {n}" for v, n in report["versions"].items()) or "none") + ".",
        "Repairs: " + (", ".join(f"{r} {n}" for r, n in report["repairs"].items()) or "none") + ".", "",
        "Source: PokeAPI (pokeapi.co), " + json.dumps(report["pokeapi"], ensure_ascii=False, sort_keys=True) + ".",
    ]
    return "\n".join(lines) + "\n"


# --- gate ---------------------------------------------------------------------

def check(catalog: dict, window: Window, *, fonts: FontWidths | None = None) -> list[dict]:
    """Findings for entries with ``dex_official`` provenance. Empty list = green."""
    found = []

    def bad(entry, code, msg):
        found.append({"id": entry["id"], "code": code, "message": msg})

    fw = fonts or _get_default_fonts()
    for entry in catalog["entries"]:
        info = entry.get("dex_official")
        if info is None:
            continue
        status = info.get("status")
        if status not in STATUSES:
            bad(entry, "status", f"unknown status {status!r}")
            continue
        target = entry.get("target", "")
        if status in ("same_version", "other_version") and not (info.get("species") and info.get("version")):
            bad(entry, "provenance", "official text without species and version")
        if not target:
            continue
        if hidden := hidden_characters(target):
            bad(entry, "hidden", "invisible characters in target: " + ", ".join(sorted(set(hidden))))
            continue
        if status not in ("same_version", "other_version"):
            if not entry.get("shortened"):
                bad(entry, "unmarked", f"target set for status {status} without shortened: true")
            elif not entry.get("reviewed_by"):
                bad(entry, "unreviewed", "shortened text without reviewed_by")
        raw, missing = encode(target)
        if missing:
            bad(entry, "glyphs", "characters without glyph: " + "".join(sorted(set(missing))))
            continue
        widths = fw.measure_bytes(raw, expand_buffers=False)
        if len(widths) > window.max_lines or max(widths) > window.max_line_px:
            bad(entry, "window", f"{len(widths)} lines, widest {max(widths)} px (window {window.max_line_px} px, "
                                 f"{window.max_lines} lines)")
        if any(b in (0xFA, 0xFB) for b in raw):
            bad(entry, "scroll", "\\l or \\p in a Pokédex text")
        if found_defects := defects(target):
            bad(entry, "defect", ", ".join(found_defects))
        budget = entry.get("max_bytes")
        if budget and entry.get("placement") != "relocate" and len(raw) + 1 > budget:
            bad(entry, "bytes", f"{len(raw) + 1} bytes > max_bytes {budget}")
    return found
