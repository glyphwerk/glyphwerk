"""HTTP side of the Werkstatt: ``/api/werkstatt/*``, a mixin of the studio's request handler.

Every function of the Werkstatt tab is an endpoint, so a script or an AI agent can do what a person does in the
window: read the texts with source, map and context, search, run the checks, confirm texts, fill in context and
keep the team glossary. Changing a text goes through ``POST /api/edit`` (table ``texts``), as everywhere in the
studio, and then counts as ``verbessert``. See ``docs/WERKSTATT.md``.
"""

from __future__ import annotations

import hashlib
import json
import threading
import zlib
from pathlib import Path

from glyphwerk.desk import hackprofile, pokeapi, textedit, werkstatt

MAX_N = 500
_LOCK = threading.Lock()   # the first build of rows and checks takes seconds; do it once, not per request


def _api_error(msg: str, code: int = 400) -> Exception:
    from glyphwerk.desk.app import ApiError  # lazily: app imports this module
    return ApiError(msg, code)


def _lang(code: str, default: str) -> str:
    c = (code or "").strip().lower()[:2]
    return c if c in pokeapi.LANG else default


class WerkstattApi:
    """Mixin for ``Handler``; uses ``self.studio``, ``self._json``, ``self._body`` and ``self._send``."""

    # ------------------------------------------------------------ state
    def _ws(self):
        st = self.studio
        st.need_rom()
        prof = st.need_profile()
        key = "werkstatt:" + prof.id
        store = st.cache.get(key)
        if store is None:
            try:
                store = st.cache[key] = werkstatt.Store(prof.folder)
            except ValueError as exc:
                raise _api_error(str(exc), 500) from exc
        return st, prof, store

    def _ws_source(self, st, prof, store) -> tuple[bytes | None, dict]:
        """The source ROM (a second language profile of this hack) and what is known about it."""
        q = store.data.get("quelle") or {}
        crc = q.get("crc32")
        if not crc:
            return None, {}
        lp = next((x for x in prof.data.get("sprachprofile", []) if x.get("crc32") == crc), None) or {}
        info = {"crc32": crc, "sprache": q.get("sprache") or lp.get("sprache", ""), "rom": lp.get("rom", ""),
                "linie": lp.get("linie", ""), "titel": lp.get("titel", "")}
        if crc == st.identity.get("crc32"):
            info["fehler"] = "Die Quelle ist die geöffnete ROM selbst."
            return None, info
        ck = "werkstatt_quelle:" + crc
        if ck not in st.cache:
            p = Path(info["rom"]) if info["rom"] else None
            if p is None or not p.is_file():
                info["fehler"] = f"Quell-ROM nicht gefunden: {info['rom'] or '(kein Pfad)'}"
                return None, info
            data = p.read_bytes()
            if f"{zlib.crc32(data) & 0xFFFFFFFF:08x}" != crc:
                info["fehler"] = "Die Quell-ROM hat sich geändert (andere Prüfsumme). Bitte die Quelle neu wählen."
                return None, info
            st.cache[ck] = data
        return st.cache[ck], info

    def _ws_rows(self):
        st, prof, store = self._ws()
        src, info = self._ws_source(st, prof, store)
        key = "werkstatt_rows:" + (info["crc32"] if src is not None else "")
        with _LOCK:
            base = st.cache.get(key)
            if base is None:
                w = st.world()
                base = st.cache[key] = werkstatt.build_rows(st.rom, st.texts(), src, w["places"] if w["ok"] else None)
        edits = prof.edits()
        sig = hashlib.sha1(json.dumps([(e["index"], e["value"]) for e in edits if e.get("table") == "texts"],
                                      ensure_ascii=False).encode("utf-8")).hexdigest()
        return st, prof, store, werkstatt.with_edits(base, edits), info, (key, sig)

    def _ws_terms(self, st, store, info) -> werkstatt.Terms:
        a = _lang(info.get("sprache", ""), "en")
        b = _lang((st.language or {}).get("sprache", ""), "de")
        sig = json.dumps([store.data.get("glossar", []), a, b, pokeapi.status()], sort_keys=True)
        c = st.cache.get("werkstatt_terms")
        if c is None or c[0] != sig:
            c = st.cache["werkstatt_terms"] = (sig, werkstatt.glossary_terms(store, a, b))
        return c[1]

    def _ws_checks(self, st, store, rows, info, rows_sig) -> dict[str, list]:
        terms = self._ws_terms(st, store, info)
        sig = (rows_sig, store.version, id(terms))
        with _LOCK:
            c = st.cache.get("werkstatt_checks")
            if c is None or c[0] != sig:
                c = st.cache["werkstatt_checks"] = (sig, werkstatt.checks(rows, store, terms))
        return c[1]

    @staticmethod
    def _ws_view(text: str | None, expert: bool) -> str | None:
        if text is None:
            return None
        return text if expert else werkstatt.friendly(text)

    # ------------------------------------------------------------ overview
    def api_get_werkstatt_status(self, q):
        st, prof, store, rows, info, sig = self._ws_rows()
        langs = [x for x in prof.data.get("sprachprofile", []) if x.get("crc32") != st.identity.get("crc32")]
        self._json({"profil": prof.id, "name": prof.data.get("name", ""), "sprache": (st.language or {}).get("sprache", ""),
                    "quelle": info, "sprachprofile": langs, "statistik": werkstatt.statistics(rows, store),
                    "felder": werkstatt.FELD_NAMEN, "pruefungen": werkstatt.PRUEFUNGEN, "status": werkstatt.STATUS,
                    "glossar": {"team": len(store.data.get("glossar", [])), "pokeapi": pokeapi.status()}})
        # run the checks now, in the background, so the list and the checks tab open at once
        threading.Thread(target=self._ws_checks, args=(st, store, rows, info, sig), daemon=True).start()

    def api_get_werkstatt_statistik(self, q):
        st, prof, store, rows, info, _ = self._ws_rows()
        self._json({"quelle": info, **werkstatt.statistics(rows, store)})

    def api_post_werkstatt_quelle(self, q):
        """Choose the source: ``{"crc32": …}`` of a language profile, or ``{"pfad": …, "sprache": "en"}`` for a new
        ROM (it becomes a language profile of this hack). ``{}`` removes the source."""
        st, prof, store = self._ws()
        b = self._body()
        sprache = str(b.get("sprache", "")).strip()[:12]
        if b.get("pfad"):
            p = Path(str(b["pfad"]))
            if not p.is_file():
                raise _api_error(f"Datei nicht gefunden: {p}")
            if p.stat().st_size > 64 * 1024 * 1024:
                raise _api_error("zu groß für eine GBA-ROM")
            ident = hackprofile.rom_identity(p)
            if ident["crc32"] == st.identity.get("crc32"):
                raise _api_error("Das ist die geöffnete ROM selbst. Als Quelle eine ROM in der Quellsprache wählen.")
            lp = next((x for x in prof.data.get("sprachprofile", []) if x.get("crc32") == ident["crc32"]), None)
            if lp is None or lp.get("rom") != str(p):
                hackprofile.add_language(prof, ident, sprache or "en", str(b.get("linie", ""))[:40])
            crc = ident["crc32"]
        elif b.get("crc32"):
            crc = str(b["crc32"])
            if not any(x.get("crc32") == crc for x in prof.data.get("sprachprofile", [])):
                raise _api_error("kein Sprachprofil mit dieser Prüfsumme")
        else:
            crc = ""
        with store.lock:
            store.data["quelle"] = {"crc32": crc, "sprache": sprache} if crc else {}
            store.save()
        src, info = self._ws_source(st, prof, store)
        self._json({"ok": True, "quelle": info})

    def api_get_werkstatt_karten(self, q):
        st, prof, store, rows, info, _ = self._ws_rows()
        stats = werkstatt.statistics(rows, store)
        for m in stats["karten"]:
            m["kontext_felder"] = store.data["karten"].get(m["karte"], {}).get("kontext", {})
        self._json({"karten": stats["karten"], "ohne_karte": stats["ohne_karte"]})

    # ------------------------------------------------------------ texts
    def api_get_werkstatt_texte(self, q):
        """Search (see :func:`werkstatt.search`); ``experte=1`` shows game text with codes instead of prose."""
        st, prof, store, rows, info, sig = self._ws_rows()
        expert = q.get("experte") == "1"
        found = self._ws_checks(st, store, rows, info, sig)
        index = werkstatt.finding_index(found)
        hits = werkstatt.search(rows, store, q.get("q", ""), index)
        ab = max(0, int(q.get("ab", 0)))
        n = max(1, min(MAX_N, int(q.get("n", 50))))
        out = []
        for r in hits[ab:ab + n]:
            out.append({"adr": r["adr"], "text": self._ws_view(r["text"], expert),
                        "quelle": self._ws_view(r["quelle"], expert), "status": werkstatt.state(r, store),
                        "karte": r["karte"], "karte_id": r["karte_id"], "wo": r["wo"], "skript": r["skript"],
                        "kontext": store.context(r["adr"], r["karte_id"])["felder"],
                        "befunde": sorted(k for k, s in index.items() if r["adr"] in s)})
        self._json({"treffer": len(hits), "gesamt": len(rows), "ab": ab, "zeilen": out, "quelle": info})

    def api_get_werkstatt_text_id(self, adr, q):
        st, prof, store, rows, info, sig = self._ws_rows()
        key = f"{int(adr, 16):07X}"
        r = next((x for x in rows if x["adr"] == key), None)
        if r is None:
            raise _api_error("an dieser Adresse beginnt kein Text der Werkstatt", 404)
        found = self._ws_checks(st, store, rows, info, sig)
        befunde = [{"pruefung": k, **{x: f[x] for x in ("detail", "adressen", "begriffe") if x in f}}
                   for k, v in found.items() if k != "einheitlich" for f in v if key in f.get("adressen", [f["adr"]])]
        group = next((g for g in found.get("einheitlich", []) if key in g["adressen"]), None)
        if group:
            by = {x["adr"]: x for x in rows}
            group = {**group, "varianten": [{**v, "text": werkstatt.friendly(by[v["adr"]]["text"]),
                                             "raw": by[v["adr"]]["text"]} for v in group["varianten"]]}
        e = store.entry(key)
        self._json({"adr": key, "raw": r["text"], "text": werkstatt.friendly(r["text"]), "quelle_raw": r["quelle"],
                    "quelle": werkstatt.friendly(r["quelle"]) if r["quelle"] is not None else None,
                    "status": werkstatt.state(r, store), "wer": e.get("wer", ""), "zeit": e.get("zeit", ""),
                    "ki": bool(e.get("ki")), "gewollt": e.get("gewollt", []),
                    "kontext": store.context(key, r["karte_id"]), "karte": r["karte"], "karte_id": r["karte_id"],
                    "karte_kontext": store.data["karten"].get(r["karte_id"], {}).get("kontext", {}),
                    "wo": r["wo"], "sicher": r["sicher"], "skript": r["skript"], "zeiger": r["zeiger"],
                    "pruefung": textedit.check(r["text"]), "befunde": befunde, "einheitlich": group})

    def api_post_werkstatt_bestaetigen(self, q):
        """``{"adressen": [...], "wer": "Name"}`` confirms the current wording; ``"ki": true`` marks an AI agent
        (kept apart, never counted as checked by a person)."""
        st, prof, store, rows, info, _ = self._ws_rows()
        b = self._body()
        keys = b.get("adressen") or ([b["adr"]] if b.get("adr") else [])
        if not keys or len(keys) > 5000:
            raise _api_error("adressen fehlen (höchstens 5000)")
        by = {x["adr"]: x for x in rows}
        done = []
        with store.lock:
            for k in keys:
                key = f"{int(str(k), 16):07X}"
                if key not in by:
                    raise _api_error(f"{key}: kein Text der Werkstatt", 404)
                store.confirm(key, by[key]["text"], b.get("wer", ""), bool(b.get("ki")), save=False)
                done.append(key)
            store.save()
        self._json({"ok": True, "bestaetigt": done, "status": {k: werkstatt.state(by[k], store) for k in done}})

    def api_post_werkstatt_oeffnen(self, q):
        """Take a confirmation back (the text is open again). A studio edit stays ``verbessert``."""
        st, prof, store = self._ws()
        b = self._body()
        key = f"{int(str(b['adr']), 16):07X}"
        store.reopen(key)
        self._json({"ok": True, "adr": key})

    def api_post_werkstatt_kontext(self, q):
        """``{"adr": …}`` or ``{"karte": "3.1"}`` with ``"felder": {sprecher, szene, kontext, lore, stimmung, alter}``;
        ``"quelle": "ki"`` marks fields an AI agent filled in."""
        st, prof, store = self._ws()
        b = self._body()
        felder = b.get("felder") or {}
        if not isinstance(felder, dict):
            raise _api_error("felder muss ein Objekt sein")
        adr = f"{int(str(b['adr']), 16):07X}" if b.get("adr") else None
        karte = str(b["karte"]) if b.get("karte") and not adr else None
        res = store.set_context(felder, adr=adr, karte=karte, quelle=str(b.get("quelle", "mensch")))
        self._json({"ok": True, **res})

    def api_post_werkstatt_gewollt(self, q):
        """``{"adr": …, "pruefung": "platzhalter" | "glossar:Begriff" | …, "an": true}``: a finding is intended."""
        st, prof, store = self._ws()
        b = self._body()
        key = f"{int(str(b['adr']), 16):07X}"
        self._json({"ok": True, "adr": key, "gewollt": store.ignore(key, str(b.get("pruefung", "")), b.get("an", True) is not False)})

    # ------------------------------------------------------------ checks
    def api_get_werkstatt_pruefungen(self, q):
        """Counts per check; with ``nur=<check>`` also its findings (paged with ``ab`` and ``n``)."""
        st, prof, store, rows, info, sig = self._ws_rows()
        expert = q.get("experte") == "1"
        found = self._ws_checks(st, store, rows, info, sig)
        out = {"zaehler": {k: len(v) for k, v in found.items()}, "namen": werkstatt.PRUEFUNGEN,
               "quelle": bool(info) and "fehler" not in info, "glossar": len(self._ws_terms(st, store, info))}
        nur = q.get("nur", "")
        if nur:
            if nur not in found:
                raise _api_error(f"unbekannte Prüfung {nur!r}")
            by = {x["adr"]: x for x in rows}
            ab = max(0, int(q.get("ab", 0)))
            n = max(1, min(MAX_N, int(q.get("n", 50))))
            items = []
            for f in found[nur][ab:ab + n]:
                r = by[f["adr"]]
                item = {**f, "text": self._ws_view(r["text"], expert), "quelle": self._ws_view(r["quelle"], expert),
                        "karte": r["karte"], "status": werkstatt.state(r, store)}
                if nur == "einheitlich":
                    item["varianten"] = [{**v, "text": self._ws_view(by[v["adr"]]["text"], expert)} for v in f["varianten"]]
                if nur == "geteilt":
                    item["anderer"] = self._ws_view(by[f["adressen"][1]]["text"], expert)
                items.append(item)
            out.update(nur=nur, ab=ab, befunde=items)
        self._json(out)

    # ------------------------------------------------------------ glossary and export
    def api_get_werkstatt_glossar(self, q):
        st, prof, store, rows, info, _ = self._ws_rows()
        self._json({"team": store.data.get("glossar", []), "aktiv": len(self._ws_terms(st, store, info)),
                    "pokeapi": pokeapi.status()})

    def api_post_werkstatt_glossar(self, q):
        """``{"begriffe": [{"quelle": "Light of Ruin", "ziel": "Licht des Verderbens", "notiz": ""}, …]}`` replaces
        the team glossary. Team terms win over the official names."""
        st, prof, store = self._ws()
        terms = self._body().get("begriffe")
        if not isinstance(terms, list) or len(terms) > 20000:
            raise _api_error("begriffe muss eine Liste sein (höchstens 20000)")
        self._json({"ok": True, "begriffe": store.set_glossary(terms)})

    def api_get_werkstatt_export(self, q):
        """All texts as JSON lines: wording, readable form, source, state, context, map."""
        st, prof, store, rows, info, _ = self._ws_rows()
        body = "".join(json.dumps(x, ensure_ascii=False) + "\n" for x in werkstatt.export_rows(rows, store))
        self._send(200, body.encode("utf-8"), "application/x-ndjson; charset=utf-8",
                   {"Content-Disposition": f'attachment; filename="werkstatt_{prof.id}.jsonl"'})
