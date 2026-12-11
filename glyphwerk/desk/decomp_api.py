"""Studio API for decomp projects (``/api/decomp/*``) and engine profiles (``/api/engine``).

A mixin for :class:`glyphwerk.desk.app.Handler`, so the decomp part stays in its own file. Reading a project never
writes into it; ``make`` runs only after ``POST /api/decomp/build`` with ``"bestaetigt": true`` from the window.
"""

from __future__ import annotations

import json

from glyphwerk.decomp import DecompProject, NotADecomp


def _err(msg: str, code: int = 400):
    from glyphwerk.desk.app import ApiError  # app imports this module; import late to avoid the cycle
    return ApiError(msg, code)


class DecompApi:
    def _decomp(self) -> DecompProject:
        p = getattr(self.studio, "decomp", None)
        if p is None:
            raise _err("erst einen Decomp-Ordner öffnen", 409)
        return p

    # ------------------------------------------------------------ project
    def api_get_decomp_status(self, q):
        from glyphwerk.desk.app import recent
        p = getattr(self.studio, "decomp", None)
        self._json({"offen": p is not None, "projekt": p.summary() if p else None,
                    "zuletzt": recent().get("decomp", [])})

    def api_post_decomp_open(self, q):
        from glyphwerk.desk.app import remember
        folder = str(self._body().get("folder") or "").strip()
        if not folder:
            raise _err("Ordner fehlt")
        try:
            p = DecompProject(folder)
        except NotADecomp as exc:
            raise _err(str(exc)) from exc
        self.studio.decomp = p
        remember("decomp", str(p.root))
        self._json(p.summary())

    def api_post_decomp_reload(self, q):
        p = self._decomp()
        p.reload()
        self._json(p.summary())

    # ------------------------------------------------------------ data
    def api_get_decomp_items(self, q):
        self._json(self._decomp().items())

    def api_get_decomp_trainers(self, q):
        self._json(self._decomp().trainers())

    def api_get_decomp_maps(self, q):
        self._json(self._decomp().maps())

    def api_get_decomp_maps_id(self, folder, q):
        try:
            self._json(self._decomp().map(folder))
        except FileNotFoundError as exc:
            raise _err(str(exc), 404) from exc

    def api_get_decomp_texts(self, q):
        rows = self._decomp().texts()["texts"]
        needle = (q.get("q") or "").casefold()
        karte = q.get("karte") or ""
        nur = q.get("nur") or ""
        out = []
        for t in rows:
            if karte and t["map"] != karte:
                continue
            if nur == "zu_breit" and not t["zu_breit"]:
                continue
            if nur == "knapp" and not t["knapp"]:
                continue
            if nur == "nicht_messbar" and t["px"] is not None:
                continue
            if nur == "ohne_sprecher" and (t["sprecher"] or t["art"] == "c"):
                continue
            if needle and needle not in t["text"].casefold() and needle not in t["label"].casefold():
                continue
            out.append(t)
        start, n = int(q.get("ab", 0)), min(int(q.get("n", 100)), 500)
        self._json({"total": len(rows), "hits": len(out), "rows": out[start:start + n]})

    def api_get_decomp_export(self, q):
        """All texts as JSON lines (id, text, source, map, speakers, width) for the workshop and other tools."""
        body = "\n".join(json.dumps(r, ensure_ascii=False) for r in self._decomp().export_texts()) + "\n"
        self._send(200, body.encode("utf-8"), "application/x-ndjson; charset=utf-8",
                   {"Content-Disposition": 'attachment; filename="decomp_texte.jsonl"'})

    # ------------------------------------------------------------ build (only on request)
    def api_post_decomp_build(self, q):
        b = self._body()
        if b.get("bestaetigt") is not True:
            raise _err("Bauen startet make im Projektordner und braucht eine Bestätigung im Fenster", 428)
        p = self._decomp()
        try:
            self._json(p.start_build(str(b.get("ziel") or ""), int(b.get("jobs") or 0)))
        except ValueError as exc:
            raise _err(str(exc), 409) from exc

    def api_get_decomp_build(self, q):
        self._json(self._decomp().build_status() or {"laeuft": False, "log": [], "befehl": ""})

    def api_post_decomp_build_stop(self, q):
        p = self._decomp()
        p.stop_build()
        self._json(p.build_status() or {})

    # ------------------------------------------------------------ engine profile of the open ROM
    def api_get_engine(self, q):
        from glyphwerk import engines
        from glyphwerk.engines import cfru
        st = self.studio
        st.need_rom()
        res = engines.detect(st.rom)
        if res["engine"] == "cfru":
            res["profil"] = cfru.profile()
            res["tabellen"] = {k: {"offset": f"{v['offset']:07X}" if v["offset"] >= 0 else "", "umgezogen": v["moved"],
                                   "einig": v["agree"]} for k, v in cfru.tables(st.rom).items()}
        self._json(res)
