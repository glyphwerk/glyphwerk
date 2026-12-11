"""Werkstatt: the team's translation work on the open ROM.

* **Inventory:** every text the studio knows (:func:`glyphwerk.desk.content.scan_texts`), its source wording from
  a second ROM in the source language (same pointer slot), and the map and event whose script shows it.
* **State per text:** ``offen``, ``bestaetigt`` (a person confirmed it) or ``verbessert`` (a person changed it in
  the studio). Opening or reading a text changes nothing. A confirmation belongs to the wording it confirmed: when
  the text changes later outside the studio (a new build), it lapses (``veraltet``) and the text is open again.
  An AI agent may confirm too, but that is kept apart (``ki``) and never counts as checked by a person.
* **Context** per text and per map: Sprecher, Szene, Kontext, Lore/Sprachgefühl, Stimmung, Alter. Map context is
  the default for the texts of that map.
* **Checks** (after the konsistenz-filter, namens-analyse and review-prefilter tools of the Pokémon Unbound DE
  project): shared bytes, line width, placeholders, untranslated, glossary, consistency.
* **Search** over text, source, address, map, speaker and state, with field filters.

Everything is stored in ``werkstatt.json`` in the hack profile folder; ``/api/werkstatt/*`` exposes all of it to
scripts and AI agents (see ``docs/WERKSTATT.md``).
"""

from __future__ import annotations

import hashlib
import json
import re
import threading
import time
import unicodedata
from collections import Counter, defaultdict
from functools import lru_cache
from pathlib import Path

from glyphwerk.codec.pcs import encode
from glyphwerk.codec.width import _get_default_fonts
from glyphwerk.desk import content, textedit

FELDER = ("sprecher", "szene", "kontext", "lore", "stimmung", "alter")
FELD_NAMEN = {"sprecher": "Sprecher", "szene": "Szene", "kontext": "Kontext", "lore": "Lore und Sprachgefühl",
              "stimmung": "Stimmung", "alter": "Alter"}
GEPRUEFT = ("bestaetigt", "verbessert")
STATUS = ("offen", "bestaetigt", "verbessert", "veraltet", "ki")
PRUEFUNGEN = {
    "geteilt": "Geteilte Bytes: ein Text ist das Ende eines anderen, eine Änderung trifft beide",
    "breite": "Zeile breiter als das Textfenster (oder knapp mit einem langen Namen), oder Zeichen, die die "
              "Spielschrift nicht kann",
    "platzhalter": "Namen und Werte (‹Spieler›, ‹Wert 1› …) weichen von der Quelle ab",
    "unuebersetzt": "Ein Satz, der genau wie in der Quelle dasteht",
    "glossar": "Ein Begriff aus dem Glossar fehlt in der Übersetzung",
    "einheitlich": "Gleiche Quelle, verschiedene Übersetzungen",
}
TYPE_NAMES = {"Normal", "Fire", "Water", "Grass", "Electric", "Ice", "Fighting", "Poison", "Ground", "Flying",
              "Psychic", "Bug", "Rock", "Ghost", "Dragon", "Dark", "Steel", "Fairy"}
_CODE = re.compile(r"\[#F[CD][0-9A-F]+\]")
_BREAKS = re.compile(r"\\[nlp]")
_WORD = re.compile(r"[^\W\d_]{2,}")
_SIE = re.compile(r"(?<![.!?…] )(?<!^)\bSie\b")
_HEX = re.compile(r"(?:0x)?([0-9a-f]{5,7})")
_QUERY = re.compile(r'(\w+):(?:"([^"]*)"|(\S+))|"([^"]+)"|(\S+)')


def fold(s: str) -> str:
    """Casefold without accents, for search and comparisons (``Pokémon`` = ``pokemon``)."""
    s = unicodedata.normalize("NFKD", s.casefold())
    return "".join(c for c in s if not unicodedata.combining(c))


def norm(game: str) -> str:
    """Game text reduced to what a reader compares: no breaks or codes, no doubled spaces, no case."""
    return re.sub(r"\s+", " ", fold(_CODE.sub(" ", _BREAKS.sub(" ", game)))).strip()


def letters(s: str) -> str:
    return re.sub(r"[\W_]+", "", s)


def fingerprint(game: str) -> str:
    return hashlib.sha1(game.encode("utf-8")).hexdigest()[:12]


def is_sentence(game: str) -> bool:
    """At least three words: names, labels and numbers are not sentences."""
    return len(_WORD.findall(_BREAKS.sub(" ", game))) >= 3


# Rows memoize their normalized forms (``_nt`` text, ``_nq`` source): checks and search compare them many times.
def _nt(row: dict) -> str:
    v = row.get("_nt")
    if v is None:
        v = row["_nt"] = norm(row["text"])
    return v


def _nq(row: dict) -> str | None:
    if row["quelle"] is None:
        return None
    v = row.get("_nq")
    if v is None:
        v = row["_nq"] = norm(row["quelle"])
    return v


def _sentence(row: dict) -> bool:
    v = row.get("_ns")
    if v is None:
        v = row["_ns"] = row["quelle"] is not None and len(_WORD.findall(_nq(row))) >= 3
    return v


# ---------------------------------------------------------------------------------------------------- store
class Store:
    """``werkstatt.json`` of one hack profile: state, context, source and glossary of the team."""

    def __init__(self, folder: Path):
        self.path = Path(folder) / "werkstatt.json"
        self.lock = threading.RLock()
        self.version = 0   # goes up with every save, so cached checks know when marks or context changed
        self.data: dict = {"format": "glyphwerk-werkstatt/1", "quelle": {}, "texte": {}, "karten": {}, "glossar": []}
        if self.path.is_file():
            loaded = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(loaded, dict):
                raise ValueError(f"{self.path} ist keine Werkstatt-Datei")
            self.data.update(loaded)

    def save(self) -> None:
        with self.lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.data, ensure_ascii=False, indent=1), encoding="utf-8")
            tmp.replace(self.path)
            self.version += 1

    def entry(self, adr: str) -> dict:
        return self.data["texte"].get(adr, {})

    def confirm(self, adr: str, game: str, wer: str = "", ki: bool = False, save: bool = True) -> dict:
        """A person (or, marked as such, an AI agent) confirms the current wording of a text."""
        with self.lock:
            e = self.data["texte"].setdefault(adr, {})
            e.update(status="bestaetigt", fassung=fingerprint(game), wer=str(wer or "").strip()[:60], ki=bool(ki),
                     zeit=time.strftime("%Y-%m-%d %H:%M"))
            if save:
                self.save()
            return dict(e)

    def ignore(self, adr: str, key: str, on: bool = True) -> list[str]:
        """Mark a finding as intended (``platzhalter``, ``glossar:Light of Ruin`` …), so the check stays quiet."""
        if key.split(":", 1)[0] not in PRUEFUNGEN:
            raise ValueError(f"unbekannte Prüfung {key!r}")
        with self.lock:
            e = self.data["texte"].setdefault(adr, {})
            keys = set(e.get("gewollt", []))
            keys = keys | {key} if on else keys - {key}
            if keys:
                e["gewollt"] = sorted(keys)
            else:
                e.pop("gewollt", None)
                if not e:
                    del self.data["texte"][adr]
            self.save()
            return sorted(keys)

    def ignored(self, adr: str) -> set[str]:
        return set(self.data["texte"].get(adr, {}).get("gewollt", ()))

    def reopen(self, adr: str) -> None:
        with self.lock:
            e = self.data["texte"].get(adr)
            if e:
                for k in ("status", "fassung", "wer", "ki", "zeit"):
                    e.pop(k, None)
                if not e:
                    del self.data["texte"][adr]
                self.save()

    def set_context(self, felder: dict, adr: str | None = None, karte: str | None = None,
                    quelle: str = "mensch") -> dict:
        """Context fields of a text or a map. Empty values remove a field; ``quelle`` says who filled it
        (``mensch``, ``ki`` or ``spur`` for the live trace)."""
        bad = sorted(set(felder) - set(FELDER))
        if bad:
            raise ValueError("unbekannte Kontextfelder: " + ", ".join(bad))
        if (adr is None) == (karte is None):
            raise ValueError("entweder adr oder karte angeben")
        with self.lock:
            box = self.data["texte"] if adr is not None else self.data["karten"]
            key = adr if adr is not None else karte
            e = box.setdefault(key, {})
            ctx, src = e.setdefault("kontext", {}), e.setdefault("kontext_quelle", {})
            for k, v in felder.items():
                v = str(v or "").strip()[:500]
                if v:
                    ctx[k], src[k] = v, str(quelle or "mensch")[:20]
                else:
                    ctx.pop(k, None)
                    src.pop(k, None)
            out = {"kontext": dict(ctx), "kontext_quelle": dict(src)}
            if not ctx:
                e.pop("kontext", None)
                e.pop("kontext_quelle", None)
                if not e:
                    del box[key]
            self.save()
            return out

    def context(self, adr: str, karte: str = "") -> dict:
        """Context of a text with the map's context as default; ``von_karte`` names the inherited fields."""
        own = self.entry(adr).get("kontext", {})
        mapctx = self.data["karten"].get(karte, {}).get("kontext", {}) if karte else {}
        if not mapctx:
            return {"felder": dict(own), "von_karte": [], "quelle": dict(self.entry(adr).get("kontext_quelle", {}))}
        inherited = {k: v for k, v in mapctx.items() if k not in own}
        return {"felder": {**inherited, **own}, "von_karte": sorted(inherited),
                "quelle": dict(self.entry(adr).get("kontext_quelle", {}))}

    def set_glossary(self, terms: list[dict]) -> list[dict]:
        clean = []
        for t in terms:
            q, z = str(t.get("quelle", "")).strip(), str(t.get("ziel", "")).strip()
            if q and z:
                clean.append({"quelle": q[:80], "ziel": z[:80], "notiz": str(t.get("notiz", "")).strip()[:200]})
        with self.lock:
            self.data["glossar"] = clean
            self.save()
        return clean


# ---------------------------------------------------------------------------------------------------- glossary
class Terms:
    """Glossary terms (source -> target) with a first-word index, fast enough for 20,000 texts.

    Team terms match without regard to case. Official names (PokéAPI) match only as written, with a capital letter
    and not at the start of a sentence, so ``Return`` the move rings but ``return to the lab`` does not.
    """

    def __init__(self, pairs: list[tuple[str, str, str]], official: list[tuple[str, str, str]] = ()):
        self.terms: dict[str, list] = {}
        self.index: dict[str, list[str]] = defaultdict(list)
        team = {fold((s or "").strip()) for s, _, _ in pairs}
        for group, exact in ((pairs, False), (official, True)):
            for src, tgt, art in group:
                s, t = (src or "").strip(), (tgt or "").strip()
                if len(s) < 3 or (exact and (not s[0].isupper() or fold(s) in team)):
                    continue   # the team's own term wins over the official name
                # a name without a translation, the same in both languages or also a type ("Psychic") only masks
                # the shorter names in it ("Savage Spin-Out" hides "Spin Out"); it is never reported itself
                t = "" if not t or fold(s) == fold(t) or (exact and s in TYPE_NAMES) else t
                key = ("=" + s) if exact else fold(s)
                if key in self.terms:
                    if t:
                        self.terms[key][1].add(t)
                    continue
                body = r"[\s-]+".join(re.escape(w) for w in re.split(r"[\s-]+", s if exact else fold(s)) if w)
                pats = [re.compile(r"(?<!\w)" + body + r"(?!\w)")]
                if exact:
                    pats.append(re.compile(r"(?<!\w)" + body.upper() + r"(?!\w)"))   # FireRed writes POTION
                self.terms[key] = [s, {t} if t else set(), art, pats, exact]
        for key in self.terms:
            s, exact = self.terms[key][0], self.terms[key][4]
            first = re.split(r"[\s-]+", s if exact else fold(s))[0]
            self.index[fold(first)].append(key)
        self.size = sum(1 for v in self.terms.values() if v[1])

    def __len__(self) -> int:
        return self.size

    def found(self, source: str) -> list[str]:
        """Keys of the terms in a source text (game text), longest first, a longer name masking a shorter one."""
        plain = re.sub(r"\s+", " ", _CODE.sub(" ", _BREAKS.sub(" ", source)))
        folded = fold(plain)
        cands = {key for w in set(re.findall(r"\w+", folded)) for key in self.index.get(w, ())}
        hits, masked_f, masked_p = [], folded, plain
        for key in sorted(cands, key=lambda k: len(self.terms[k][0]), reverse=True):
            _, _, _, pats, exact = self.terms[key]
            text = masked_p if exact else masked_f
            m = next((m for p in pats for m in p.finditer(text) if not exact or not _sentence_start(text, m.start())), None)
            if m is None:
                continue
            hits.append(key)
            # mask in both forms; folding keeps the length for the scripts game text uses
            if len(masked_f) == len(masked_p):
                masked_f = masked_f[:m.start()] + "\0" * (m.end() - m.start()) + masked_f[m.end():]
                masked_p = masked_p[:m.start()] + "\0" * (m.end() - m.start()) + masked_p[m.end():]
        return hits

    def missing(self, source: str, target: str, target_letters: str | None = None) -> list[dict]:
        """Terms of the source whose glossary translation is not in the target. German declines names
        ("den Roten Edelstein"), so each word of the expected term needs only its stem in the target."""
        return self.missing_of(self.found(source), target_letters if target_letters is not None
                               else letters(norm(target)))

    def missing_of(self, keys: list[str], tl: str) -> list[dict]:
        out = []
        for key in keys:
            src, allowed, art, _, _ = self.terms[key]
            if allowed and not any(all(st in tl for st in _stems(a)) for a in allowed):
                out.append({"begriff": src, "erwartet": sorted(allowed), "art": art})
        return out


@lru_cache(maxsize=16384)
def _stems(term: str) -> tuple[str, ...]:
    words = [letters(w) for w in fold(term).split()]
    return tuple(w if len(w) <= 4 else w[:max(4, len(w) - 2)] for w in words if w)


def _sentence_start(text: str, pos: int) -> bool:
    before = text[:pos].rstrip()
    return not before or before[-1] in ".!?…:\"“„"


def glossary_terms(store: Store, source_lang: str = "en", target_lang: str = "de") -> Terms:
    """The team's own terms plus the official names from the PokéAPI cache (if it was loaded in the studio)."""
    team = [(t.get("quelle", ""), t.get("ziel", ""), "team") for t in store.data.get("glossar", [])]
    official = []
    try:
        from glyphwerk.desk import pokeapi
        a, b = pokeapi.LANG.get(source_lang), pokeapi.LANG.get(target_lang)
        if a and b:
            for kind in pokeapi.FILES:
                try:
                    table = pokeapi.names(kind)
                except FileNotFoundError:
                    continue
                official += [(v[a], v.get(b, ""), kind) for v in table.values() if a in v]
    except ImportError:  # pragma: no cover
        pass
    return Terms(team, official)


# ---------------------------------------------------------------------------------------------------- inventory
def _proper_start(rom: bytes, a: int) -> bool:
    """A text that begins after the end of another (0xFF) or after padding, not in the middle of a word."""
    if a == 0:
        return True
    p = rom[a - 1]
    return p == 0xFF or (p == 0x00 and (a < 2 or rom[a - 2] in (0x00, 0xFF)))


def build_rows(rom: bytes, texts: list[dict], source: bytes | None = None, places=None,
               bruchstuecke: bool = False) -> list[dict]:
    """One row per text as the ROM file has it: wording, source wording, map and event.
    Studio edits come on top with :func:`with_edits` (cheap, so the rows themselves can be cached).

    A text that no script shows and that begins in the middle of other text is left out unless ``bruchstuecke``:
    such a "text" is almost always a table word that happens to point there, and it would stay open forever.
    """
    script = {s for slots in content.script_text_slots(rom).values() for s in slots}
    keep = [t for t in texts if bruchstuecke or _proper_start(rom, t["adr"]) or any(s in script for s in t["zeiger"])]
    pairs = content.pair(keep, source) if source else {}
    rows = []
    for t in keep:
        key = f"{t['adr']:07X}"
        game = content.text_of(rom, t["adr"], t["ende"])[0]
        src = content.text_of(source, pairs[t["adr"]])[0] if t["adr"] in pairs else None
        slots = [s for s in t["zeiger"] if s in script]
        row = {"adr": key, "a": t["adr"], "ende": t["ende"], "text": game, "quelle": src, "verbessert": False,
               "zeiger": t["n_zeiger"], "skript": bool(slots), "karte": "", "karte_id": "", "wo": "", "sicher": False}
        if places is not None:
            for slot in slots:
                w = places.where(slot, near=0x400)
                if w:
                    row.update(karte=w["karte"], karte_id=f"{w['group']}.{w['num']}", wo=w["wo"], sicher=w["sicher"])
                    break
        rows.append(row)
    return rows


def with_edits(rows: list[dict], edits: list[dict]) -> list[dict]:
    """The rows with the hack profile's text edits applied (``verbessert``: a person changed it in the studio)."""
    edited = {e["index"]: e["value"] for e in edits if e.get("table") == "texts"}
    if not edited:
        return rows
    return [{**r, "text": edited[r["adr"]], "verbessert": True, "_nt": None} if r["adr"] in edited else r
            for r in rows]


_FD_LABEL = {"01": "Spieler", "02": "Wert 1", "03": "Wert 2", "04": "Wert 3", "05": "Kumpel", "06": "Rivale"}


def friendly(game: str) -> str:
    """Game text for people: no line or box codes (paragraphs instead), names and values as ‹Spieler›,
    colours and pauses left out. The expert mode shows the game text itself."""
    s = textedit.to_plain(game)
    s = re.sub(r"\[#FD([0-9A-F]{2})\]", lambda m: "‹" + _FD_LABEL.get(m.group(1), "Name") + "›", s)
    return re.sub(r" {2,}", " ", re.sub(r"\[#FC[0-9A-F]+\]", "", s)).strip()


def state(row: dict, store: Store) -> str:
    if row["verbessert"]:
        return "verbessert"
    e = store.data["texte"].get(row["adr"])
    if not e or e.get("status") != "bestaetigt":
        return "offen"
    if e.get("fassung") != fingerprint(row["text"]):
        return "veraltet"
    return "ki" if e.get("ki") else "bestaetigt"


def translated(row: dict) -> bool | None:
    if row["quelle"] is None:
        return None
    return _nq(row) != _nt(row)


# ---------------------------------------------------------------------------------------------------- statistics
def statistics(rows: list[dict], store: Store) -> dict:
    """Totals and progress per map. ``uebersetzt`` needs a source ROM; ``geprueft`` counts people only."""
    keys = ("texte", "mit_quelle", "uebersetzt", "geprueft", "bestaetigt", "verbessert", "veraltet", "ki")
    tot = dict.fromkeys(keys, 0)
    maps: dict[str, dict] = {}
    for r in rows:
        st = state(r, store)
        c = (1, int(r["quelle"] is not None), int(bool(translated(r))), int(st in GEPRUEFT), int(st == "bestaetigt"),
             int(st == "verbessert"), int(st == "veraltet"), int(st == "ki"))
        for k, v in zip(keys, c, strict=True):
            tot[k] += v
        if r["karte_id"]:
            m = maps.get(r["karte_id"])
            if m is None:
                m = maps[r["karte_id"]] = {"karte": r["karte_id"], "name": r["karte"], **dict.fromkeys(keys, 0)}
            for k, v in zip(keys, c, strict=True):
                m[k] += v
    tot["offen"] = tot["texte"] - tot["geprueft"]
    for m in maps.values():
        m["offen"] = m["texte"] - m["geprueft"]
        m["kontext"] = bool(store.data["karten"].get(m["karte"], {}).get("kontext"))
    per_map = sorted(maps.values(), key=lambda m: (m["geprueft"] / m["texte"], -m["texte"], m["karte"]))
    return {"gesamt": tot, "quelle_geladen": tot["mit_quelle"] > 0, "karten": per_map,
            "ohne_karte": tot["texte"] - sum(m["texte"] for m in maps.values()),
            "mit_kontext": sum(1 for r in rows if store.entry(r["adr"]).get("kontext"))}


# ---------------------------------------------------------------------------------------------------- search
def parse_query(q: str) -> tuple[dict[str, str], list[str]]:
    """``karte:"Route 3" sprecher:oma status:offen hallo`` -> ({karte, sprecher, status}, [hallo])."""
    filters, words = {}, []
    for m in _QUERY.finditer(q or ""):
        if m.group(1):
            filters[m.group(1).casefold()] = fold(m.group(2) if m.group(2) is not None else m.group(3))
        else:
            words.append(fold(m.group(4) or m.group(5)))
    return filters, words


def search(rows: list[dict], store: Store, q: str = "", findings: dict[str, set] | None = None) -> list[dict]:
    """Rows that match every word (in text, source, address, map or speaker) and every filter.

    Filters: ``karte:``, ``sprecher:``, ``status:`` (offen, bestaetigt, verbessert, veraltet, ki, geprueft),
    ``quelle:`` (words in the source), ``text:`` (words in the translation), ``adr:``, ``pruefung:`` (a check name,
    needs ``findings``), ``kontext:ja|nein``. An address alone jumps to that text.
    """
    filters, words = parse_query(q)
    unknown = sorted(set(filters) - {"karte", "sprecher", "status", "quelle", "text", "adr", "pruefung", "kontext"})
    if unknown:
        raise ValueError("unbekannter Filter: " + ", ".join(unknown) +
                         " (bekannt: karte, sprecher, status, quelle, text, adr, pruefung, kontext)")
    hexq = _HEX.fullmatch(words[0]) if len(words) == 1 and not filters else None
    needs_ctx = "sprecher" in filters or "kontext" in filters or bool(words)
    out, exact = [], []
    for r in rows:
        if hexq and r["adr"].casefold().lstrip("0") == hexq.group(1).lstrip("0"):
            exact.append(r)
            continue
        ctx = store.context(r["adr"], r["karte_id"])["felder"] if needs_ctx else {}
        speaker = fold(ctx.get("sprecher", "") + " " + r["wo"]) if needs_ctx else ""
        ok = True
        for k, v in filters.items():
            if k == "karte":
                ok = v in fold(r["karte"]) or v == r["karte_id"]
            elif k == "sprecher":
                ok = v in speaker
            elif k == "status":
                st = state(r, store)
                ok = (st in GEPRUEFT) if v == "geprueft" else st == v
            elif k == "quelle":
                ok = r["quelle"] is not None and all(w in _nq(r) for w in v.split())
            elif k == "text":
                ok = all(w in _nt(r) for w in v.split())
            elif k == "adr":
                ok = r["adr"].casefold().startswith(v.removeprefix("0x"))
            elif k == "pruefung":
                ok = findings is not None and r["adr"] in findings.get(v, set())
            elif k == "kontext":
                ok = bool(ctx) == (v in ("ja", "1", "true"))
            if not ok:
                break
        if not ok:
            continue
        if words:
            hay = " ".join((_nt(r), _nq(r) or "", r["adr"].casefold(), fold(r["karte"]), speaker))
            if not all(w in hay for w in words):
                continue
        out.append(r)
    return exact + out


# ---------------------------------------------------------------------------------------------------- checks
@lru_cache(maxsize=65536)
def _fit(game: str) -> tuple[tuple[int, ...], tuple[int, ...], tuple[int, ...], tuple[str, ...]]:
    """(widths with the widest name or value, lines too wide already without them, lines that only overflow
    when a name or value is as long as it can be, characters the font cannot show)."""
    chk = textedit.check(game)
    raw, _ = encode(game)
    bare = _get_default_fonts().measure_bytes(raw, expand_buffers=False) if raw else []
    over = tuple(i for i in chk["zu_breit"] if i <= len(bare) and bare[i - 1] > textedit.BOX_PX)
    tight = tuple(i for i in chk["zu_breit"] if i not in over)
    return tuple(chk["zeilen"]), over, tight, tuple(chk["nicht_darstellbar"])


def _names(game: str) -> Counter:
    """Name and value placeholders; colours and pauses may change with the wording, these may not."""
    return Counter(c for c in _CODE.findall(game) if c.startswith("[#FD"))


def checks(rows: list[dict], store: Store, terms: Terms | None = None, nur: str | None = None) -> dict[str, list]:
    """Findings per check (see ``PRUEFUNGEN``). Every finding names the address(es) it is about."""
    if nur and nur not in PRUEFUNGEN:
        raise ValueError(f"unbekannte Prüfung {nur!r} (bekannt: {', '.join(PRUEFUNGEN)})")
    want = [nur] if nur else list(PRUEFUNGEN)
    out: dict[str, list] = {k: [] for k in want}
    off = _intended(store)
    if "geteilt" in out:
        ordered = sorted(rows, key=lambda r: r["a"])
        for prev, cur in zip(ordered, ordered[1:], strict=False):
            if cur["a"] < prev["ende"] and not off(prev["adr"], "geteilt") and not off(cur["adr"], "geteilt"):
                out["geteilt"].append({"adr": prev["adr"], "adressen": [prev["adr"], cur["adr"]],
                                       "detail": f"{cur['adr']} ist das Ende von {prev['adr']}"})
    for r in rows:
        game = r["text"]
        if "breite" in out and not off(r["adr"], "breite"):
            zeilen, wide, tight, bad = _fit(game)
            if not r["skript"]:   # only script texts are known to sit in the message box
                wide, tight = (), ()
            if wide or tight or bad:
                d = []
                if wide:
                    d.append("Zeile " + ", ".join(f"{i} ({zeilen[i - 1]} px)" for i in wide) +
                             f" breiter als {textedit.BOX_PX} px")
                if tight:
                    d.append("knapp: Zeile " + ", ".join(str(i) for i in tight) +
                             " nur zu breit, wenn ein Name oder Wert die volle Länge hat")
                if bad:
                    d.append("nicht darstellbar: " + " ".join(bad))
                out["breite"].append({"adr": r["adr"], "detail": "; ".join(d), "knapp": not wide and not bad})
        if r["quelle"] is None:
            continue
        if "platzhalter" in out and not off(r["adr"], "platzhalter"):
            a, b = _names(r["quelle"]), _names(game)
            if a != b:
                miss, extra = a - b, b - a
                d = (["fehlt: " + " ".join(friendly(c) for c in sorted(miss.elements()))] if miss else []) + \
                    (["zusätzlich: " + " ".join(friendly(c) for c in sorted(extra.elements()))] if extra else [])
                out["platzhalter"].append({"adr": r["adr"], "detail": "; ".join(d)})
        if "unuebersetzt" in out and _sentence(r) and _nq(r) == _nt(r) and not off(r["adr"], "unuebersetzt"):
            out["unuebersetzt"].append({"adr": r["adr"], "detail": "gleich wie die Quelle"})
        if "glossar" in out and terms is not None and len(terms):
            memo = r.get("_gf")
            if memo is None or memo[0] is not terms:
                memo = r["_gf"] = (terms, terms.found(r["quelle"]))
            miss = terms.missing_of(memo[1], letters(_nt(r))) if memo[1] else []
            miss = [m for m in miss if not off(r["adr"], "glossar:" + m["begriff"])]
            if miss:
                out["glossar"].append({"adr": r["adr"], "begriffe": miss,
                                       "detail": "; ".join(f"{m['begriff']} → {' / '.join(m['erwartet'])}" for m in miss)})
    if "einheitlich" in out:
        out["einheitlich"] = consistency(rows, store, terms)
    return out


def _intended(store: Store):
    """``off(adr, key)``: a person marked this finding (or the whole check) as intended for this text."""
    marks = {a: set(e["gewollt"]) for a, e in store.data["texte"].items() if e.get("gewollt")}

    def off(adr: str, key: str) -> bool:
        g = marks.get(adr)
        return bool(g) and (key in g or key.split(":", 1)[0] in g)
    return off


def consistency(rows: list[dict], store: Store, terms: Terms | None = None) -> list[dict]:
    """Groups of the same source sentence with different translations, with a suggestion.

    The rules follow the Unbound DE konsistenz-filter: the glossary goes before the majority; a group that spans several
    maps or speakers, or mixes formal "Sie" and "du", gets "Kontext prüfen" and no winner, because the same
    sentence can be meant differently by different people.
    """
    groups: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        if r["quelle"] is not None and _sentence(r) and translated(r):
            groups[_nq(r)].append(r)
    out = []
    off = _intended(store)
    for members in groups.values():
        variants: dict[str, list[dict]] = defaultdict(list)
        for r in members:
            variants[_nt(r)].append(r)
        if len(variants) < 2 or any(off(r["adr"], "einheitlich") for r in members):
            continue
        places = {r["karte_id"] for r in members if r["karte_id"]}
        speakers = {store.context(r["adr"], r["karte_id"])["felder"].get("sprecher", "") for r in members} - {""}
        formal = {bool(_SIE.search(_BREAKS.sub(" ", v[0]["text"]))) for v in variants.values()}
        ranked = sorted(variants.values(), key=lambda v: (-len(v), v[0]["a"]))
        vorschlag, grund = None, ""
        reasons = [x for x, on in (("verschiedene Karten", len(places) > 1), ("verschiedene Sprecher", len(speakers) > 1),
                                   ("Sie und du gemischt", len(formal) > 1)) if on]
        if reasons:
            grund = "Kontext prüfen: " + ", ".join(reasons)
        else:
            if terms is not None and len(terms):
                clean = [v for v in ranked if not terms.missing(v[0]["quelle"], v[0]["text"], letters(_nt(v[0])))]
                if 0 < len(clean) < len(ranked):
                    vorschlag, grund = clean[0][0], "Glossar"
            if vorschlag is None and len(ranked[0]) > len(ranked[1]):
                vorschlag, grund = ranked[0][0], f"Mehrheit ({len(ranked[0])} von {len(members)})"
            if vorschlag is None:
                grund = "Gleichstand: bitte entscheiden"
        out.append({"adr": members[0]["adr"], "adressen": [r["adr"] for r in members],
                    "varianten": [{"adr": v[0]["adr"], "anzahl": len(v), "adressen": [r["adr"] for r in v]}
                                  for v in ranked],
                    "vorschlag": vorschlag["adr"] if vorschlag else None, "grund": grund,
                    "detail": f"{len(ranked)} Fassungen für {len(members)} Stellen · {grund}"})
    out.sort(key=lambda g: (-len(g["varianten"]), -len(g["adressen"]), g["adr"]))
    return out


def finding_index(found: dict[str, list]) -> dict[str, set]:
    return {k: {a for f in v for a in f.get("adressen", [f["adr"]])} for k, v in found.items()}


# ---------------------------------------------------------------------------------------------------- export
def export_rows(rows: list[dict], store: Store) -> list[dict]:
    """One record per text for scripts and AI agents: wording, source, state, context, place."""
    out = []
    for r in rows:
        ctx = store.context(r["adr"], r["karte_id"])
        e = store.entry(r["adr"])
        out.append({"id": r["adr"], "text": r["text"], "lesbar": friendly(r["text"]), "quelle": r["quelle"],
                    "status": state(r, store), "uebersetzt": translated(r), "skript": r["skript"],
                    "karte": r["karte"], "karte_id": r["karte_id"], "wo": r["wo"], "kontext": ctx["felder"],
                    "bestaetigt_von": e.get("wer", ""), "bestaetigt_am": e.get("zeit", "")})
    return out
