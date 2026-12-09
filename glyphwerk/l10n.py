"""Translation catalogs: gettext PO exchange and per-string game checks.

A catalog is plain JSON that a project extracts from its own sources::

    {"schema_version": 1, "source_language": "en", "language": "de",
     "entries": [{"id": "intro.oak.01", "source": "Hello, {PLAYER}!",
                  "target": "Hallo, {PLAYER}!", "window": "msgbox_standard",
                  "max_bytes": 32, "context": "Professor, first meeting"}]}

``export_po`` writes a standard PO file that Weblate, Crowdin, Poedit or
Lokalise can load (``msgctxt`` carries the stable id). ``import_po`` merges the
translations back and refuses entries whose source changed meanwhile.
``check_catalog`` runs the game rules per string: PCS encodability, control
code parity, window width and line count per page, and the in-place byte budget.
"""
from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ET
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from glyphwerk.codec.pcs import FC_ARGS, encode
from glyphwerk.codec.width import FontWidths
from glyphwerk.glossary import TermBase, validate_glossary
from glyphwerk.profile import GameProfile, WindowSpec

_ID = re.compile(r"[A-Za-z0-9_.:/-]{1,200}")
_LINE_CONTROLS = {0xFE, 0xFA, 0xFB}


@dataclass(frozen=True)
class Finding:
    id: str
    code: str
    message: str
    severity: str = "error"

    def as_dict(self) -> dict[str, str]:
        return {"id": self.id, "code": self.code, "severity": self.severity, "message": self.message}


def load_catalog(path: str | Path) -> dict:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    validate_catalog(data)
    return data


def validate_catalog(data: dict) -> None:
    if data.get("schema_version") != 1:
        raise ValueError(f"Unsupported catalog schema_version: {data.get('schema_version')!r}")
    entries = data.get("entries")
    if not isinstance(entries, list) or not entries:
        raise ValueError("Catalog needs a non-empty entries list")
    seen = set()
    for entry in entries:
        key = entry.get("id")
        if not isinstance(key, str) or not _ID.fullmatch(key):
            raise ValueError(f"Invalid entry id: {key!r}")
        if key in seen:
            raise ValueError(f"Duplicate entry id: {key}")
        seen.add(key)
        for field in ("source", "target", "display"):
            if not isinstance(entry.get(field, ""), str):
                raise ValueError(f"{key}: {field} must be a string")
        budget = entry.get("max_bytes")
        if budget is not None and (type(budget) is not int or budget < 1):
            raise ValueError(f"{key}: max_bytes must be a positive integer")
        placement = entry.get("placement", "in-place")
        if placement not in {"in-place", "relocate"}:
            raise ValueError(f"{key}: placement must be 'in-place' or 'relocate'")


# --- gettext PO -------------------------------------------------------------

def _po_quote(text: str) -> str:
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"').replace("\t", "\\t").replace("\n", "\\n") + '"'


_PO_ESCAPES = {"\\": "\\", '"': '"', "n": "\n", "t": "\t", "r": "\r"}


def _po_unquote(token: str, where: str) -> str:
    if len(token) < 2 or token[0] != '"' or token[-1] != '"':
        raise ValueError(f"{where}: expected a quoted PO string")
    body, out, i = token[1:-1], [], 0
    while i < len(body):
        ch = body[i]
        if ch == "\\":
            if i + 1 >= len(body) or body[i + 1] not in _PO_ESCAPES:
                raise ValueError(f"{where}: unsupported escape")
            out.append(_PO_ESCAPES[body[i + 1]])
            i += 2
            continue
        if ch == '"':
            raise ValueError(f"{where}: unescaped quote")
        out.append(ch)
        i += 1
    return "".join(out)


def export_po(catalog: dict) -> str:
    validate_catalog(catalog)
    lines = [
        'msgid ""',
        'msgstr ""',
        _po_quote(f"Language: {catalog.get('language', '')}\n"),
        _po_quote("MIME-Version: 1.0\n"),
        _po_quote("Content-Type: text/plain; charset=UTF-8\n"),
        _po_quote("Content-Transfer-Encoding: 8bit\n"),
        _po_quote("X-Generator: glyphwerk\n"),
        "",
    ]
    for entry in catalog["entries"]:
        notes = []
        if entry.get("context"):
            notes.append(str(entry["context"]))
        if entry.get("window"):
            notes.append(f"window: {entry['window']}")
        if entry.get("max_bytes"):
            notes.append(f"max bytes incl. terminator: {entry['max_bytes']}")
        if entry.get("display"):
            notes.append(f"shown in game as: {entry['display']}")
        if entry.get("placement") == "relocate":
            notes.append("planned for relocation: may exceed max bytes")
        notes.append(r"keep {PLAYER}-style codes; \n \l \p are line/page breaks")
        lines += [f"#. {note}".replace("\n", " ") for note in notes]
        if entry.get("review") == "ai" and entry.get("target"):
            lines.append("#, fuzzy")
        lines += [f"msgctxt {_po_quote(entry['id'])}", f"msgid {_po_quote(entry['source'])}",
                  f"msgstr {_po_quote(entry.get('target', ''))}", ""]
    return "\n".join(lines)


def parse_po(text: str) -> dict[str, tuple[str, str, bool]]:
    """Return ``{msgctxt: (msgid, msgstr, fuzzy)}``; the header entry is skipped."""
    result: dict[str, tuple[str, str, bool]] = {}
    current: dict[str, str] = {}
    field = None
    fuzzy = False

    def flush() -> None:
        nonlocal current, field, fuzzy
        is_header = current.get("msgid") == "" and "msgctxt" not in current
        if current and not is_header:
            key = current.get("msgctxt")
            if key is None:
                raise ValueError("PO entry without msgctxt (Glyphwerk ids live there)")
            if key in result:
                raise ValueError(f"Duplicate msgctxt in PO: {key}")
            if "msgstr" not in current:
                raise ValueError(f"{key}: missing msgstr")
            result[key] = (current["msgid"], current["msgstr"], fuzzy)
        current, field, fuzzy = {}, None, False

    for number, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        where = f"line {number}"
        if not line:
            flush()
            continue
        if line.startswith("#,"):
            fuzzy = fuzzy or "fuzzy" in [flag.strip() for flag in line[2:].split(",")]
            continue
        if line.startswith("#"):
            continue
        match = re.match(r"(msgctxt|msgid|msgstr|msgid_plural|msgstr\[\d+\])\s+(.*)$", line)
        if match:
            field = match.group(1)
            if field in current or ("msgstr" in current and field in ("msgctxt", "msgid")):
                flush()
            if field.startswith(("msgid_plural", "msgstr[")):
                raise ValueError(f"{where}: plural forms are not supported for game text")
            current[field] = _po_unquote(match.group(2), where)
        elif line.startswith('"') and field:
            current[field] += _po_unquote(line, where)
        else:
            raise ValueError(f"{where}: cannot parse PO line")
    flush()
    return result


def import_po(catalog: dict, po_text: str, *, keep_fuzzy: bool = False) -> tuple[dict, list[Finding]]:
    """Merge PO translations into a copy of ``catalog``. Source drift and unknown ids are findings."""
    return _merge(catalog, parse_po(po_text), keep_fuzzy=keep_fuzzy)


def _merge(catalog: dict, units: dict[str, tuple[str, str, bool]], *, keep_fuzzy: bool) -> tuple[dict, list[Finding]]:
    validate_catalog(catalog)
    merged = json.loads(json.dumps(catalog))
    findings = []
    by_id = {entry["id"]: entry for entry in merged["entries"]}
    for key, (source, target, fuzzy) in units.items():
        entry = by_id.get(key)
        if entry is None:
            findings.append(Finding(key, "unknown-id", "Exchange file entry has no catalog entry"))
            continue
        if source != entry["source"]:
            findings.append(Finding(key, "source-changed", "Source text changed since export; re-export and review"))
            continue
        if fuzzy and target and not keep_fuzzy:
            findings.append(Finding(key, "fuzzy", "Unconfirmed (fuzzy/initial) translation not imported", "warning"))
            continue
        if target:
            entry["target"] = target
            if not fuzzy:
                entry.pop("review", None)  # a human confirmed it in the translation tool
    return merged, findings


# --- XLIFF 2.0 --------------------------------------------------------------

XLIFF_NS = "urn:oasis:names:tc:xliff:document:2.0"
_DONE_STATES = {"translated", "reviewed", "final"}


def export_xliff(catalog: dict) -> str:
    """Write an XLIFF 2.0 document; ``unit/@name`` carries the Glyphwerk id."""
    validate_catalog(catalog)
    ET.register_namespace("", XLIFF_NS)
    q = f"{{{XLIFF_NS}}}"
    root = ET.Element(q + "xliff", {"version": "2.0", "srcLang": catalog.get("source_language", "en"),
                                    "trgLang": catalog.get("language", "")})
    file_el = ET.SubElement(root, q + "file", {"id": "glyphwerk"})
    for number, entry in enumerate(catalog["entries"], 1):
        unit = ET.SubElement(file_el, q + "unit", {"id": f"u{number}", "name": entry["id"]})
        notes = [(c, str(entry[k])) for c, k in (("context", "context"), ("window", "window"), ("max-bytes", "max_bytes"))
                 if entry.get(k)]
        if entry.get("placement") == "relocate":
            notes.append(("placement", "relocate"))
        if notes:
            notes_el = ET.SubElement(unit, q + "notes")
            for category, text in notes:
                ET.SubElement(notes_el, q + "note", {"category": category}).text = text
        confirmed = entry.get("target") and entry.get("review") != "ai"
        segment = ET.SubElement(unit, q + "segment", {"state": "translated" if confirmed else "initial"})
        ET.SubElement(segment, q + "source").text = entry["source"]
        if entry.get("target"):
            ET.SubElement(segment, q + "target").text = entry["target"]
    ET.indent(root)
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, encoding="unicode") + "\n"


def parse_xliff(text: str) -> dict[str, tuple[str, str, bool]]:
    """Return ``{id: (source, target, unconfirmed)}``. DTDs and inline markup are rejected."""
    if "<!DOCTYPE" in text or "<!ENTITY" in text:
        raise ValueError("XLIFF with DOCTYPE or entities is not accepted")
    root = ET.fromstring(text)
    q = f"{{{XLIFF_NS}}}"
    if root.tag != q + "xliff" or root.get("version") != "2.0":
        raise ValueError("Expected an XLIFF 2.0 document")
    result: dict[str, tuple[str, str, bool]] = {}
    for unit in root.iter(q + "unit"):
        key = unit.get("name") or unit.get("id")
        segments = unit.findall(q + "segment")
        if len(segments) != 1:
            raise ValueError(f"{key}: expected exactly one segment per unit")
        segment = segments[0]
        source_el, target_el = segment.find(q + "source"), segment.find(q + "target")
        for element in (source_el, target_el):
            if element is not None and len(element):
                raise ValueError(f"{key}: inline XLIFF markup is not supported; keep codes as plain text")
        if source_el is None:
            raise ValueError(f"{key}: segment without source")
        if key in result:
            raise ValueError(f"Duplicate unit in XLIFF: {key}")
        target = (target_el.text or "") if target_el is not None else ""
        result[key] = (source_el.text or "", target, segment.get("state", "initial") not in _DONE_STATES)
    return result


def import_xliff(catalog: dict, xliff_text: str, *, keep_fuzzy: bool = False) -> tuple[dict, list[Finding]]:
    """Merge XLIFF 2.0 translations; segments in state ``initial`` count as unconfirmed."""
    return _merge(catalog, parse_xliff(xliff_text), keep_fuzzy=keep_fuzzy)


# --- glossary prefill -------------------------------------------------------

def fill_from_glossary(catalog: dict, terms: list[dict], *, overwrite: bool = False) -> tuple[dict, dict]:
    """Fill entries whose entire source is an unambiguous glossary term.

    Only whole-string matches are filled; surrounding spaces from fixed-width
    game tables are ignored for the match and preserved in the target. A source
    with several different targets (``Psychic`` as a type and a move) is skipped
    instead of guessed. Filled entries keep provenance: ``translated_by`` names
    the term base and ``review`` stays ``ai`` until a person confirms the text.
    """
    validate_catalog(catalog)
    terms = validate_glossary({"terms": terms})
    grouped: dict[str, list[dict]] = {}
    for term in terms:
        grouped.setdefault(term["source"], []).append(term)

    merged = json.loads(json.dumps(catalog))
    stats = {"matched": 0, "filled": 0, "already_translated": 0, "ambiguous": 0, "by_kind": Counter()}
    for entry in merged["entries"]:
        source = entry["source"]
        core = source.strip()
        candidates = grouped.get(core)
        if not candidates:
            continue
        category = entry.get("category")
        applicable = [term for term in candidates
                      if not term.get("categories") or category in term["categories"]]
        if not applicable:
            continue
        stats["matched"] += 1
        targets = sorted({term["target"] for term in applicable})
        if len(targets) != 1:
            stats["ambiguous"] += 1
            continue
        if entry.get("target") and not overwrite:
            stats["already_translated"] += 1
            continue
        # Game tables pad cells with spaces; keep the source's surrounding
        # whitespace so the filled target stays in the same visual column.
        prefix = source[: len(source) - len(source.lstrip())]
        suffix = source[len(source.rstrip()):]
        entry["target"] = prefix + targets[0] + suffix
        entry["review"] = "ai"
        entry["translated_by"] = "PokeAPI glossary"
        kinds = sorted({term["kind"] for term in applicable if term.get("kind")})
        if len(kinds) == 1:
            entry["category"] = f"{kinds[0]}_names"
        for kind in kinds:
            stats["by_kind"][kind] += 1
        stats["filled"] += 1

    stats["by_kind"] = dict(sorted(stats["by_kind"].items()))
    return merged, stats


# --- game checks ------------------------------------------------------------

def control_codes(raw: bytes) -> Counter:
    """Count non-layout control sequences (FC/FD/F7-F9) in PCS bytes."""
    codes: Counter = Counter()
    i = 0
    while i < len(raw):
        b = raw[i]
        if b in (0xF7, 0xF8, 0xF9, 0xFD):
            codes[raw[i:i + 2].hex()] += 1
            i += 2
        elif b == 0xFC and i + 1 < len(raw):
            length = 2 + FC_ARGS.get(raw[i + 1], 1)
            codes[raw[i:i + length].hex()] += 1
            i += length
        else:
            i += 1
    return codes


def is_short_form(display: str, full: str) -> bool:
    """True when ``display`` abbreviates ``full``: its letters appear in order, word starts are kept.

    ``Schlangenbl.`` and ``Unheils-Kl.`` shorten ``Schlangenblick`` and ``Unheilsklauen``;
    ``Giftblick`` does not shorten ``Schlangenblick`` (it is a different name).
    """
    def letters(text: str) -> str:
        return "".join(ch for ch in text.casefold() if ch.isalnum())

    short, long_ = letters(display), letters(full)
    if not short or short[0] != long_[:1]:
        return False
    position = 0
    for ch in short:
        position = long_.find(ch, position) + 1
        if position == 0:
            return False
    return True


def widest_glyph_px(fonts: FontWidths) -> int:
    """Widest printable glyph (control bytes F7-FF excluded): the worst case per character."""
    return max((w for b, w in fonts.width_by_byte.items() if b < 0xF7), default=6)


def window_fonts(profile: GameProfile, window: WindowSpec, fonts: FontWidths) -> FontWidths:
    """Fonts whose placeholder widths are the window's worst case (profile ``placeholders`` set)."""
    if window.placeholders is None:
        return fonts
    widest = widest_glyph_px(fonts)
    sizes = {code: spec.worst_px(widest) for code, spec in profile.placeholder_sets[window.placeholders].items()}
    return FontWidths(fonts.width_by_byte, {**fonts.buffer_max_px, **sizes})


def check_entry(entry: dict, profile: GameProfile, fonts: FontWidths, termbase: TermBase | None = None) -> list[Finding]:
    key, target = entry["id"], entry.get("target", "")
    if not target:
        return [Finding(key, "untranslated", "No translation yet", "warning")]
    findings = []
    if termbase is not None:
        for term, allowed in termbase.missing(entry["source"], target, entry.get("category")):
            findings.append(Finding(key, "glossary", f"{term!r} must be translated as {' or '.join(map(repr, allowed))}"))
    display = entry.get("display")
    if display:
        if not is_short_form(display, target):
            findings.append(Finding(key, "display-form", f"Display {display!r} is not a short form of {target!r}",
                                    "warning"))
        target = display  # the game shows the display form; all render checks apply to it
    raw, bad = encode(target)
    if bad:
        findings.append(Finding(key, "unencodable", f"Characters not in the game font: {''.join(sorted(set(bad)))}"))
    source_raw, _ = encode(entry["source"])
    missing = control_codes(source_raw) - control_codes(raw)
    extra = control_codes(raw) - control_codes(source_raw)
    if missing or extra:
        findings.append(Finding(key, "control-codes",
                                f"Control codes differ from source (missing {sorted(missing)}, extra {sorted(extra)})"))
    budget = entry.get("max_bytes")
    if budget is not None and len(raw) + 1 > budget:
        if entry.get("placement") == "relocate":
            findings.append(Finding(key, "relocation",
                                    f"{len(raw) + 1} bytes incl. terminator; planned for relocation "
                                    f"(in-place budget {budget})", "warning"))
        else:
            findings.append(Finding(key, "byte-budget", f"{len(raw) + 1} bytes incl. terminator > {budget}"))
    window_name = entry.get("window")
    if window_name:
        window = profile.windows.get(window_name)
        if window is None:
            findings.append(Finding(key, "unknown-window", f"Window {window_name!r} is not in profile {profile.profile_id}"))
        else:
            limit = f"{window.limit_px} px" + (f" ({window.max_line_px} px minus reserve {window.reserve_px})"
                                               if window.reserve_px else "")
            worst = " with worst-case placeholders" if window.placeholders else ""
            for page_no, page in enumerate(window_fonts(profile, window, fonts).measure_pages(raw), 1):
                if len(page) > window.max_lines:
                    findings.append(Finding(key, "too-many-lines",
                                            f"Page {page_no}: {len(page)} lines > {window.max_lines}"))
                for line_no, width in enumerate(page, 1):
                    if width > window.limit_px:
                        findings.append(Finding(key, "line-too-wide",
                                                f"Page {page_no} line {line_no}: {width} px{worst} > {limit}"))
    return findings


def check_catalog(catalog: dict, profile: GameProfile, *, fonts: FontWidths | None = None,
                  glossary: list[dict] | None = None) -> list[Finding]:
    validate_catalog(catalog)
    base = fonts or FontWidths.load()
    fonts = FontWidths(base.width_by_byte, profile.buffer_max_px)
    termbase = TermBase(glossary) if glossary else None
    return [finding for entry in catalog["entries"] for finding in check_entry(entry, profile, fonts, termbase)]


def coverage(catalog: dict) -> dict[str, int | float]:
    total = len(catalog["entries"])
    done = sum(1 for entry in catalog["entries"] if entry.get("target"))
    return {"total": total, "translated": done, "percent": round(100 * done / total, 2) if total else 0.0}


def width_audit(catalog: dict, profile: GameProfile, *, window: str | None = None,
                limit_px: int | None = None, exclude_categories: tuple[str, ...] = (),
                fonts: FontWidths | None = None, worst: int = 25,
                expand_buffers: bool = True, max_lines: int | None = None) -> dict:
    """Measure every translated entry and report lines wider than their window.

    ``check`` only measures entries that name a ``window``. A catalog can be
    complete without any window fields, so this audit measures all of them:
    ``window`` is the default for entries without a ``window`` field, while an
    entry's own window still wins. ``limit_px`` overrides the width for every
    entry, which is useful while calibrating a box against a real screenshot.

    Pages are also counted against the window's ``max_lines`` (or ``max_lines``
    when given). A fixed page (``\\n``) does not scroll: a native capture showed
    the third line of a three-line page disappear. Two cases stay silent, so
    the audit only reports growth a translation introduced:

    * a page that contains ``\\l`` scrolls on purpose;
    * a page is only flagged when it holds more lines than the source page at
      the same position, because an English page that already uses more lines
      shows what the box can display.

    The report is deterministic: categories sort by name, the worst lists by
    width (or line count) and id.
    """
    validate_catalog(catalog)
    base = fonts or FontWidths.load()
    fonts = FontWidths(base.width_by_byte, profile.buffer_max_px)
    excluded = set(exclude_categories)
    unknown: list[str] = []
    unencodable: list[str] = []
    by_category: dict[str, dict[str, int]] = {}
    overflow_entries = overflow_lines = measured = targets = 0
    overfull_page_entries = 0
    overfull_rows: list[dict] = []
    max_px = 0
    worst_rows: list[dict] = []
    for entry in catalog["entries"]:
        category = entry.get("category", "uncategorized")
        if category in excluded:
            continue
        target = entry.get("display") or entry.get("target", "")
        if not target:
            continue
        targets += 1
        name = entry.get("window") or window
        spec = profile.windows.get(name) if name else None
        if name and spec is None:
            unknown.append(entry["id"])
            continue
        limit = limit_px if limit_px is not None else (spec.limit_px if spec else None)
        if limit is None:
            raise ValueError("width audit needs a window or a pixel limit")
        raw, bad = encode(target)
        if bad:
            unencodable.append(entry["id"])
        measure_fonts = window_fonts(profile, spec, fonts) if spec else fonts
        pages = measure_fonts.measure_pages(raw, expand_buffers=expand_buffers)
        measured += 1
        line_limit = max_lines if max_lines is not None else (spec.max_lines if spec else None)
        if line_limit is not None:
            raw_pages = bytes(raw).split(b"\xFB")
            source_raw, _ = encode(entry.get("source", ""))
            source_pages = measure_fonts.measure_pages(source_raw, expand_buffers=expand_buffers)
            for page_no, page in enumerate(pages):
                if page_no < len(raw_pages) and b"\xFA" in raw_pages[page_no]:
                    continue  # \l scrolls on purpose
                lines = len(page)
                source_lines = len(source_pages[page_no]) if page_no < len(source_pages) else None
                if lines > line_limit and (source_lines is None or lines > source_lines):
                    overfull_page_entries += 1
                    if worst > 0:
                        overfull_rows.append({
                            "id": entry["id"], "category": category, "window": name,
                            "page": page_no + 1, "lines": lines,
                            "source_lines": source_lines,
                        })
                    break
        entry_max = max((max(page) for page in pages if page), default=0)
        max_px = max(max_px, entry_max)
        hits = [(page_no, line_no, width)
                for page_no, page in enumerate(pages, 1)
                for line_no, width in enumerate(page, 1) if width > limit]
        stats = by_category.setdefault(category, {"entries": 0, "overflow_entries": 0,
                                                   "overflow_lines": 0, "max_px": 0})
        stats["entries"] += 1
        stats["max_px"] = max(stats["max_px"], entry_max)
        if not hits:
            continue
        overflow_entries += 1
        overflow_lines += len(hits)
        stats["overflow_entries"] += 1
        stats["overflow_lines"] += len(hits)
        if worst <= 0:
            continue
        if len(worst_rows) < worst or entry_max > worst_rows[-1]["max_px"]:
            worst_rows.append({
                "id": entry["id"], "category": category, "window": name,
                "max_px": entry_max,
                "lines": [{"page": page, "line": line, "px": width} for page, line, width in hits[:10]],
            })
            worst_rows.sort(key=lambda row: (-row["max_px"], row["id"]))
            del worst_rows[worst:]
    overfull_rows.sort(key=lambda row: (-row["lines"], row["id"]))
    del overfull_rows[worst:]
    return {
        "ok": not overflow_entries and not overfull_page_entries and not unknown and not unencodable,
        "profile_id": profile.profile_id,
        "window": window,
        "limit_px": limit_px,
        "max_lines": max_lines,
        "expand_buffers": expand_buffers,
        "entries": len(catalog["entries"]),
        "targets": targets,
        "measured": measured,
        "overflow_entries": overflow_entries,
        "overflow_lines": overflow_lines,
        "overfull_page_entries": overfull_page_entries,
        "max_px": max_px,
        "unknown_windows": unknown,
        "unencodable": unencodable,
        "by_category": dict(sorted(by_category.items())),
        "worst": worst_rows,
        "overfull_pages": overfull_rows,
    }
