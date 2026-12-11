"""HTTP API and window of the desktop studio. ``glyphwerk desk [--rom ROM] [--port N] [--no-window]``.

Local only: binds 127.0.0.1, checks the Host header, and every API call needs the session token that is written
into the page. Files are only ever created new (exports get a fresh name); nothing the user opened is overwritten.
"""

from __future__ import annotations

import argparse
import json
import os
import secrets
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from glyphwerk.codec.pcs import decode as pcs_decode
from glyphwerk.codec.pcs import encode as pcs_encode
from glyphwerk.desk import agent_exchange, content, hackprofile, maps, pokeapi, saves, tables, textedit, trace
from glyphwerk.desk import cheats as cheatmod
from glyphwerk.desk.emu import EmuError, Emulator, load_mgba, rgbx_to_png
from glyphwerk.desk.lanes import LanePool

STATIC = Path(__file__).with_name("static")
MAX_BODY = 8 * 1024 * 1024


class ApiError(Exception):
    def __init__(self, msg: str, code: int = 400):
        super().__init__(msg)
        self.code = code


def rgba_png(w: int, h: int, rgba: bytes) -> bytes:
    import struct
    import zlib
    rows = b"".join(b"\0" + rgba[y * w * 4:(y + 1) * w * 4] for y in range(h))

    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows, 6)) + chunk(b"IEND", b""))


def _release_a(emu, f0: int) -> None:
    deadline = time.monotonic() + 2
    while emu.frame_no < f0 + 8 and time.monotonic() < deadline:
        time.sleep(0.01)
    emu.held_by_cheat &= ~1


def _parts(e: dict) -> list[dict]:
    """The byte changes of one edit: several for a moved text (new place plus every pointer), else one."""
    return e.get("teile") or [{"offset": e["offset"], "bytes": e["bytes"], "orig": e["orig"]}]


def new_file(folder: Path, stem: str, suffix: str) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    for n in range(1, 10000):
        p = folder / f"{stem}_{n:03d}{suffix}"
        if not p.exists():
            return p
    raise ApiError("zu viele Dateien mit diesem Namen")


class Studio:
    """Everything one window works on: the emulator, the ROM's tables, the hack profile."""

    def __init__(self):
        self.emu = Emulator()
        self.runner = cheatmod.Runner(self.emu)
        self.search = cheatmod.RamSearch()
        self.lanes = LanePool()
        self.agent_proposals = agent_exchange.Proposals()
        self.rom: bytes = b""
        self.rom_path: Path | None = None
        self.identity: dict = {}
        self.profile: hackprofile.HackProfile | None = None
        self.language: dict | None = None
        self.book: cheatmod.CheatBook | None = None
        self.builtin: list[cheatmod.Cheat] = []
        self.cache: dict = {}
        self.trace: trace.Trace | None = None
        self._trace_try = 0.0
        self.lock = threading.RLock()
        self.mgba_error = ""
        try:
            load_mgba()
        except EmuError as exc:
            self.mgba_error = str(exc)

    # ------------------------------------------------------------ ROM and profile
    def open_rom(self, path: str, save: str | None = None, play: bool = True) -> dict:
        p = Path(path)
        if not p.is_file():
            raise ApiError(f"Datei nicht gefunden: {p}")
        if p.stat().st_size > 64 * 1024 * 1024:
            raise ApiError("zu groß für eine GBA-ROM")
        with self.lock:
            self.lanes.stop_all()
            for cid in list(self.runner.on):
                self.runner.disable(cid)
            self.stop_trace()
            self.rom = p.read_bytes()
            self.rom_path = p
            self.identity = hackprofile.rom_identity(p)
            self.cache = {}
            self.profile, self.language = hackprofile.find_for(self.identity)
            self.book = cheatmod.CheatBook(self.profile.folder / "cheats.json") if self.profile else None
            self.builtin = cheatmod.builtin(self.rom)
            remember("roms", str(p))
        if play and not self.mgba_error:
            self.emu.load(p, save)
            self._apply_edits()
        return self.status()

    def need_rom(self):
        if not self.rom:
            raise ApiError("erst eine ROM öffnen", 409)

    def need_profile(self) -> hackprofile.HackProfile:
        if not self.profile:
            raise ApiError("für diese ROM gibt es noch kein Hack-Profil: unter Profile anlegen", 409)
        return self.profile

    def status(self) -> dict:
        return {"emu": self.emu.status(), "rom": self.identity or None,
                "profile": self.profile.to_dict() if self.profile else None, "language": self.language,
                "mgba": not self.mgba_error, "mgba_error": self.mgba_error, "pokeapi": pokeapi.status(),
                "recent": recent(), "lanes": self.lanes.summary(), "home": str(hackprofile.home())}

    # ------------------------------------------------------------ tables (cached per ROM)
    def items(self) -> dict:
        self.need_rom()
        if "items" not in self.cache:
            t = tables.find_items(self.rom)
            rows = tables.read_items(self.rom, t) if t["ok"] else []
            self.cache["items"] = {"table": t, "rows": rows}
        out = self.cache["items"]
        edits = {(e["index"], e["field"]): e["value"] for e in (self.profile.edits() if self.profile else [])
                 if e.get("table") == "items"}
        rows = []
        for r in out["rows"]:
            r = dict(r)
            for f in ("name", "price"):
                if (r["index"], f) in edits:
                    r[f + "_neu"] = edits[(r["index"], f)]
            rows.append(r)
        return {"table": {k: v for k, v in out["table"].items()}, "rows": rows}

    def icons_offset(self) -> int:
        if "icons" not in self.cache:
            t = self.items()["table"]
            self.cache["icons"] = tables.find_item_icons(self.rom, t.get("count", 0)) if t.get("ok") else -1
        return self.cache["icons"]

    def shops(self) -> list[dict]:
        self.need_rom()
        if "shops" not in self.cache:
            it = self.items()
            names = [r["name"] for r in sorted(it["rows"], key=lambda r: r["index"])]
            count = it["table"].get("count", 0)
            self.cache["shops"] = tables.find_shops(self.rom, count, names) if count else []
        return self.cache["shops"]

    def world(self) -> dict:
        """Maps, event index and 'what happens where' (cached per ROM)."""
        self.need_rom()
        if "world" not in self.cache:
            res = maps.read_maps(self.rom)
            if not res["ok"]:
                self.cache["world"] = {"ok": False, "reason": res.get("reason", ""), "maps": [], "places": None,
                                       "items": {}, "trainers": {}}
            else:
                pl = maps.Places(res["maps"])
                self.cache["world"] = {"ok": True, "offset": res["offset"], "names_offset": res["names_offset"],
                                       "maps": res["maps"], "places": pl, "names": res.get("names", []),
                                       "items": maps.item_sources(self.rom, res["maps"], pl),
                                       "trainers": maps.trainer_places(self.rom, pl)}
        return self.cache["world"]

    def texts(self) -> list[dict]:
        self.need_rom()
        if "texts" not in self.cache:
            self.cache["texts"] = content.scan_texts(self.rom)
        return self.cache["texts"]

    # ------------------------------------------------------------ live trace
    def live_trace(self) -> dict:
        """Start (or keep) the live trace and return what the game does right now."""
        self.need_rom()
        if not self.emu.core:
            return {"aktiv": False, "hinweis": "Das Spiel läuft nicht."}
        if self.trace is None:
            w = self.world()
            if not w["ok"]:
                return {"aktiv": False, "hinweis": "Keine Kartentabelle in dieser ROM: " + w.get("reason", "")}
            starts = {t["adr"] for t in self.texts()}
            self.trace = trace.Trace(self.rom, w["maps"], w["places"], starts,
                                     lambda adr: self.text_now(adr)[:600], w.get("names"))
        tr = self.trace
        if "spur" not in self.emu.frame_hooks:
            now = time.monotonic()
            if now - self._trace_try < 1.0:
                return {"aktiv": False, "hinweis": tr.note or "sucht …"}
            self._trace_try = now
            if not tr.detect(self.emu):
                return {"aktiv": False, "hinweis": tr.note}
            self.emu.frame_hooks["spur"] = tr.hook
        return tr.state(self.emu)

    def stop_trace(self) -> None:
        self.emu.frame_hooks.pop("spur", None)
        self.trace = None

    def shop_places(self) -> list[dict]:
        w = self.world()
        out = []
        for s in self.shops():
            s = dict(s)
            where = w["places"].where(s["command"]) if w["places"] and isinstance(s.get("command"), int) else None
            s["ort"] = where
            out.append(s)
        return out

    def names(self, kind: str) -> list[str]:
        self.need_rom()
        key = "names_" + kind
        if key not in self.cache:
            if kind == "items":
                self.cache[key] = [r["name"] for r in sorted(self.items()["rows"], key=lambda r: r["index"])]
            else:
                hk, stride = {"species": ("species_names", 11), "moves": ("move_names", 13),
                              "abilities": ("ability_names", 13)}[kind]
                t = tables.name_table(self.rom, hk, stride)
                self.cache[key] = t.get("names", [])
        return self.cache[key]

    # ------------------------------------------------------------ edits
    def edit(self, body: dict) -> dict:
        prof = self.need_profile()
        table, field = body.get("table"), body.get("field")
        if table == "items":
            t = self.items()["table"]
            off, data = tables.item_edit_bytes(self.rom, t, int(body["index"]), field, body["value"])
        elif table == "shops":
            shop = next((s for s in self.shops() if s["list"] == int(body["list"])), None)
            if not shop:
                raise ApiError("Laden nicht gefunden")
            off, data = tables.shop_edit_bytes(shop, [int(v) for v in body["value"]])
            body["index"], field = shop["list"], "items"
        elif table == "texts":
            return self.edit_text(body)
        else:
            raise ApiError("unbekannte Tabelle")
        edits = [e for e in prof.edits() if not (e["table"] == table and e["index"] == body["index"] and e["field"] == field)]
        edits.append({"table": table, "index": body["index"], "field": field, "value": body["value"],
                      "offset": off, "bytes": data.hex(), "orig": self.rom[off:off + len(data)].hex(),
                      "zeit": time.strftime("%Y-%m-%d %H:%M")})
        prof.set_edits(edits)
        self._apply_edits()
        return {"ok": True, "edits": len(edits)}

    def edit_text(self, body: dict) -> dict:
        """A text in plain prose (``text``) or as game text (``raw``, expert mode), live in the running game."""
        prof = self.need_profile()
        adr = int(str(body["adr"]), 16)
        t = next((x for x in self.texts() if x["adr"] == adr), None)
        if t is None:
            raise ApiError("an dieser Adresse beginnt kein bekannter Text")
        game = body["raw"] if body.get("raw") is not None else textedit.from_plain(body["text"], self.text_now(adr))
        chk = textedit.check(game)
        if chk["nicht_darstellbar"]:
            raise ApiError("Diese Zeichen kann die Spielschrift nicht: " + " ".join(chk["nicht_darstellbar"]))
        raw = pcs_encode(game)[0] + b"\xff"
        key = f"{adr:07X}"
        others = [e for e in prof.edits() if not (e["table"] == "texts" and e["index"] == key)]
        taken = [(p["offset"], p["offset"] + len(bytes.fromhex(p["bytes"]))) for e in others for p in _parts(e)]
        try:
            parts = textedit.placement(self.rom, adr, t["ende"], raw, taken)
        except ValueError as exc:
            raise ApiError(str(exc)) from exc
        others.append({"table": "texts", "index": key, "field": "text", "value": game, "teile": parts,
                       "offset": parts[0]["offset"], "bytes": parts[0]["bytes"], "orig": parts[0]["orig"],
                       "umzug": len(parts) > 1, "zeit": time.strftime("%Y-%m-%d %H:%M")})
        prof.set_edits(others)
        self._apply_edits()
        if self.trace is not None:
            self.trace.text_starts.add(parts[0]["offset"])
        return {"ok": True, "text": game, "pruefung": chk, "umzug": len(parts) > 1,
                "adresse": f"{parts[0]['offset']:07X}", "edits": len(others)}

    def replay(self, body: dict) -> dict:
        """Back to just before a scene and press A once, so an edited text shows at once."""
        emu, tr = self.emu, self.trace
        nr = body.get("szene")
        if tr is not None and nr is not None and int(nr) in tr.scenes:
            with emu.lock:
                emu._need().load_raw_state(tr.scenes[int(nr)])
                emu._reapply_patches()
        elif body.get("bild") is not None:
            emu.rewind_to_frame(int(body["bild"]) - 2)
        else:
            raise ApiError("keine Szene zum Wiederholen")
        emu.held_by_cheat |= 1  # A (bit 0) for a moment, as if the player talked again
        threading.Thread(target=_release_a, args=(emu, emu.frame_no), daemon=True).start()
        return {"ok": True}

    def text_now(self, adr: int) -> str:
        """The text as the running game has it (with live edits), else as in the ROM file."""
        if self.emu.core is not None:
            try:
                raw = self.emu.read(0x08000000 + adr, 1200)
                return pcs_decode(raw[: raw.find(b"\xff")] if b"\xff" in raw else raw)
            except EmuError:
                pass
        return content.text_of(self.rom, adr)[0]

    def _apply_edits(self) -> None:
        if not self.profile or self.emu.core is None:
            return
        for name in [n for n in self.emu.patches if n.startswith("edit:")]:
            self.emu.unpatch_rom(name)
        for e in self.profile.edits():
            try:
                for k, p in enumerate(_parts(e)):
                    self.emu.patch_rom(f"edit:{e['table']}:{e['index']}:{e['field']}:{k}", p["offset"], bytes.fromhex(p["bytes"]),
                                       expect=bytes.fromhex(p["orig"]))
            except EmuError as exc:
                self.emu.error = str(exc)

    def export_rom(self) -> dict:
        prof = self.need_profile()
        self.need_rom()
        data = bytearray(self.rom)
        n = 0
        for e in prof.edits():
            for p in _parts(e):
                o, b, orig = p["offset"], bytes.fromhex(p["bytes"]), bytes.fromhex(p["orig"])
                if bytes(data[o:o + len(orig)]) != orig:
                    raise ApiError(f"Änderung {e['table']} {e['index']} passt nicht mehr zur ROM (Original geändert?)")
                data[o:o + len(b)] = b
            n += 1
        out = new_file(prof.folder / "exporte", self.rom_path.stem + "_bearbeitet", ".gba")
        out.write_bytes(bytes(data))
        return {"path": str(out), "edits": n}

    # ------------------------------------------------------------ cheats
    def all_cheats(self) -> list[dict]:
        rows = []
        for c in self.builtin + (list(self.book.cheats.values()) if self.book else []):
            d = c.to_dict()
            d["an"] = c.id in self.runner.on
            d.pop("ops", None)
            d["ops_n"] = len(c.ops)
            rows.append(d)
        return rows

    def cheat(self, cid: str) -> cheatmod.Cheat:
        for c in self.builtin:
            if c.id == cid:
                return c
        if self.book and cid in self.book.cheats:
            return self.book.cheats[cid]
        raise ApiError("Cheat nicht gefunden", 404)


# ---------------------------------------------------------------- recent files
def _recent_path() -> Path:
    return hackprofile.home() / "desk" / "zuletzt.json"


def recent() -> dict:
    try:
        return json.loads(_recent_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"roms": [], "ordner": []}


def remember(kind: str, value: str) -> None:
    r = recent()
    lst = [v for v in r.get(kind, []) if v != value]
    r[kind] = [value] + lst[:11]
    p = _recent_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(r, ensure_ascii=False, indent=1), encoding="utf-8")


def native_dialog(kind: str, start: str = "") -> str:
    """A Windows/macOS/Linux file dialog via tkinter, in its own process so it never blocks the server."""
    code = ("import sys,tkinter as t;from tkinter import filedialog as f;r=t.Tk();r.withdraw();r.attributes('-topmost',1);"
            "k=sys.argv[1];s=sys.argv[2] or None;"
            "p=f.askdirectory(initialdir=s) if k=='ordner' else f.askopenfilename(initialdir=s,filetypes="
            "[('GBA-ROM','*.gba')] if k=='rom' else [('Spielstand','*.sav *.srm *.sa1'),('Zustand','*.ss0 *.ss1 *.ss2 *.ss3 *.ss4 *.ss5 *.ss6 *.ss7 *.ss8 *.ss9'),('Alle','*.*')]);"
            "print(p or '')")
    r = subprocess.run([sys.executable, "-c", code, kind, start], capture_output=True, text=True, timeout=600)
    return r.stdout.strip()


# ---------------------------------------------------------------- HTTP
class Handler(BaseHTTPRequestHandler):
    agent_key = None

    def agent_route(self, method, name, q):
        routes = {
            ("GET", "texts"): lambda: self.api_get_agent_texts(q),
            ("GET", "text"): lambda: self.api_get_agent_text(q),
            ("POST", "preview"): lambda: self.api_post_agent_preview(q),
            ("POST", "propose"): lambda: self.api_post_agent_propose(q),
            ("POST", "import"): lambda: self.api_post_agent_import(q),
            ("GET", "trainers"): lambda: self.api_get_trainers({k: q[k] for k in ("q", "ab", "n") if k in q} | {"paged": True}),
            ("GET", "items"): lambda: self.api_get_agent_items(q),
            ("GET", "maps"): lambda: self.api_get_maps(q),
            ("GET", "map"): lambda: self.api_get_maps_id(q["id"], {}),
            ("GET", "trace"): lambda: self.api_get_agent_trace(q),
            ("GET", "flags"): lambda: self.api_get_flags(q),
            ("GET", "saves"): lambda: self.api_get_agent_saves(q),
            ("GET", "screenshot"): lambda: self.api_get_emu_screenshot(q),
            ("GET", "export"): lambda: self.api_get_agent_export(q),
        }
        route = routes.get((method, name))
        if route is None:
            raise ApiError("Dieser Pfad steht Agenten nicht zur Verfügung.", 403)
        route()

    studio: Studio
    sitzung: str
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):  # quiet
        pass

    # helpers
    def _host_ok(self) -> bool:
        host = (self.headers.get("Host") or "").split(":")[0]
        return host in ("127.0.0.1", "localhost")

    def _send(self, code: int, body: bytes, ctype: str, extra: dict | None = None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj, code: int = 200):
        self._send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

    def _read_body(self) -> None:
        """Always consume the request body first, so a handler that ignores it cannot leave it on a keep-alive
        connection (the next request would start in the middle of it)."""
        n = int(self.headers.get("Content-Length") or 0)
        if n > MAX_BODY:
            self.close_connection = True
            raise ApiError("Anfrage zu groß", 413)
        self._raw = self.rfile.read(n) if n else b""

    def _body(self) -> dict:
        return json.loads(self._raw or b"{}")

    def _raw_body(self) -> bytes:
        return self._raw

    # routing
    def do_GET(self):
        self._route("GET")

    def do_POST(self):
        self._route("POST")

    def _route(self, method: str):
        self._raw = b""
        try:
            self._read_body()
        except ApiError as exc:
            return self._json({"error": str(exc)}, exc.code)
        if not self._host_ok():
            return self._send(403, b"forbidden", "text/plain")
        url = urlsplit(self.path)
        path, q = url.path, {k: v[-1] for k, v in parse_qs(url.query).items()}
        try:
            agent = self.headers.get("X-Glyphwerk-Agent")
            if agent is not None:
                if (not self.agent_key or not secrets.compare_digest(agent.encode(), self.agent_key.encode())
                        or not path.startswith("/api/agent/")):
                    raise ApiError("Agenten-Zugriff verweigert.", 403)
                return self.agent_route(method, path.removeprefix("/api/agent/"), q)
            if method == "GET" and not path.startswith("/api/"):
                return self._static(path)
            if self.headers.get("X-Glyphwerk-Token") != self.sitzung and q.get("t") != self.sitzung:
                raise ApiError("Token fehlt", 403)
            fn = getattr(self, "api_" + method.lower() + "_" + path[5:].replace("/", "_").replace("-", "_").replace(".", "_"), None)
            if fn is None:
                parts = path[5:].split("/")
                fn = getattr(self, f"api_{method.lower()}_{parts[0]}_{parts[1]}_id", None) if len(parts) >= 3 else None
                if fn is not None:
                    return fn(parts[2], q)
                fn = getattr(self, f"api_{method.lower()}_{parts[0]}_id", None) if len(parts) == 2 else None
                if fn is None:
                    raise ApiError("unbekannter Pfad", 404)
                return fn(parts[1], q)
            if method == "POST":
                return fn(q)
            return fn(q)
        except (BrokenPipeError, ConnectionResetError):
            pass  # the page went away; nobody to answer
        except ApiError as exc:
            self._json({"error": str(exc)}, exc.code)
        except (EmuError, ValueError, KeyError, TypeError, FileNotFoundError, OSError) as exc:
            self._json({"error": f"{type(exc).__name__}: {exc}"}, 400)
        except Exception as exc:  # never drop the connection without an answer
            self._json({"error": f"interner Fehler: {type(exc).__name__}: {exc}"}, 500)

    def _static(self, path: str):
        if path in ("/", "/index.html"):
            html = (STATIC / "index.html").read_text(encoding="utf-8").replace("__GLYPHWERK_TOKEN__", self.sitzung)
            return self._send(200, html.encode("utf-8"), "text/html; charset=utf-8",
                              {"Content-Security-Policy": "default-src 'self'; img-src 'self' data: blob:; "
                                                          "style-src 'self' 'unsafe-inline'; script-src 'self'; connect-src 'self'"})
        f = (STATIC / path.lstrip("/")).resolve()
        if STATIC.resolve() not in f.parents or not f.is_file():
            return self._send(404, b"not found", "text/plain")
        ctype = {".js": "text/javascript", ".css": "text/css", ".png": "image/png", ".svg": "image/svg+xml",
                 ".woff2": "font/woff2", ".json": "application/json"}.get(f.suffix, "application/octet-stream")
        self._send(200, f.read_bytes(), ctype + ("; charset=utf-8" if ctype.startswith("text") else ""))

    # ------------------------------------------------------------ general
    def api_get_status(self, q):
        self._json(self.studio.status())

    def api_post_dialog(self, q):
        b = self._body()
        self._json({"path": native_dialog(b.get("kind", "rom"), b.get("start", ""))})

    def api_post_rom_open(self, q):
        b = self._body()
        self._json(self.studio.open_rom(b["path"], b.get("save") or None, b.get("play", True)))

    def api_post_shutdown(self, q):
        self._json({"ok": True})
        threading.Thread(target=self.server.shutdown, daemon=True).start()

    # ------------------------------------------------------------ emulator
    def api_get_emu_stream(self, q):
        """Chunked stream of frames: 4 bytes frame number (LE) + 240*160*4 bytes RGBX, until the client goes away."""
        emu = self.studio.emu
        self.send_response(200)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Transfer-Encoding", "chunked")
        self.end_headers()
        last = -1
        try:
            while True:
                n, frame = emu.wait_frame(last, 0.5)
                if n == last:
                    if emu.paused:
                        continue
                    continue
                last = n
                payload = n.to_bytes(4, "little") + frame
                self.wfile.write(f"{len(payload):X}\r\n".encode() + payload + b"\r\n")
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
            return

    def api_get_emu_frame(self, q):
        self._send(200, self.studio.emu.frame, "application/octet-stream", {"X-Frame": str(self.studio.emu.frame_no)})

    def api_get_emu_screenshot(self, q):
        self._send(200, self.studio.emu.screenshot_png(), "image/png")

    def api_post_emu_screenshot(self, q):
        prof = self.studio.profile
        folder = (prof.folder if prof else hackprofile.home() / "desk") / "bilder"
        p = new_file(folder, time.strftime("bild_%Y%m%d"), ".png")
        p.write_bytes(self.studio.emu.screenshot_png())
        self._json({"path": str(p)})

    def api_post_emu_keys(self, q):
        self.studio.emu.set_keys(self._body().get("keys", []))
        self._send(204, b"", "text/plain")

    def api_post_emu_control(self, q):
        b, emu = self._body(), self.studio.emu
        a = b.get("action")
        if a == "pause":
            emu.paused = True
        elif a == "resume":
            emu.paused = False
        elif a == "toggle":
            emu.paused = not emu.paused
        elif a == "reset":
            emu.reset()
        elif a == "speed":
            emu.set_speed(b.get("speed", 1))
        else:
            raise ApiError("unbekannte Aktion")
        self._json(emu.status())

    def api_get_emu_states(self, q):
        emu = self.studio.emu
        self._json({"states": [{"id": s.id, "name": s.name, "frame": s.frame, "created": s.created}
                               for s in emu.snapshots],
                    "rewind_seconds": emu.status()["rewind_seconds"]})

    def api_get_emu_thumb_id(self, sid, q):
        emu = self.studio.emu
        s = next((s for s in emu.snapshots + emu.rewind if s.id == int(sid)), None)
        if not s:
            raise ApiError("kein Zustand", 404)
        self._send(200, rgbx_to_png(s.thumb, 240, 160), "image/png")

    def api_post_emu_state(self, q):
        b, emu = self._body(), self.studio.emu
        a = b.get("action")
        if a == "snapshot":
            s = emu.snapshot(b.get("name", ""))
            return self._json({"id": s.id, "name": s.name})
        if a == "restore":
            s = emu.restore(int(b["id"]))
            return self._json({"id": s.id})
        if a == "rewind":
            s = emu.rewind_seconds(float(b.get("seconds", 5)))
            return self._json({"frame": s.frame})
        if a == "rename":
            for s in emu.snapshots:
                if s.id == int(b["id"]):
                    s.name = str(b.get("name", s.name))[:60]
            return self._json({"ok": True})
        if a == "forget":  # removes it from the list in memory only; files are never touched
            emu.snapshots = [s for s in emu.snapshots if s.id != int(b["id"])]
            return self._json({"ok": True})
        if a == "export":
            data = emu.export_state(int(b["id"]))
            prof = self.studio.profile
            folder = (prof.folder if prof else hackprofile.home() / "desk") / "zustaende"
            p = new_file(folder, (self.studio.rom_path.stem if self.studio.rom_path else "spiel"), ".ss0")
            p.write_bytes(data)
            return self._json({"path": str(p)})
        if a == "import":
            p = Path(b["path"])
            h = saves.read_state_header(p.read_bytes())
            if not h.get("state"):
                raise ApiError("kein mGBA-Zustand")
            if emu.session.crc32 and h["crc32"] != f"{emu.session.crc32:08x}":
                raise ApiError(f"Zustand gehört zu einer anderen ROM (CRC {h['crc32']})")
            s = emu.import_state(h["raw"], p.name)
            return self._json({"id": s.id})
        raise ApiError("unbekannte Aktion")

    def api_post_emu_savefile(self, q):
        """Write the game's current save memory to a new .sav (never over an existing file)."""
        emu, b = self.studio.emu, self._body()
        folder = Path(b["folder"]) if b.get("folder") else ((self.studio.profile.folder if self.studio.profile
                                                             else hackprofile.home() / "desk") / "spielstaende")
        p = new_file(folder, (self.studio.rom_path.stem if self.studio.rom_path else "spiel"), ".sav")
        p.write_bytes(emu.save_data())
        self._json({"path": str(p)})

    def api_get_emu_mem(self, q):
        addr, n = int(q["addr"], 16), min(int(q.get("len", 256)), 4096)
        self._json({"addr": f"{addr:08X}", "hex": self.studio.emu.read(addr, n).hex()})

    def api_post_emu_mem(self, q):
        b = self._body()
        self.studio.emu.write(int(b["addr"], 16), bytes.fromhex(b["hex"]))
        self._json({"ok": True})

    def api_get_emu_live(self, q):
        from glyphwerk.bot.live import MemoryDump, read_live_map
        emu = self.studio.emu
        with emu.lock:
            dump = MemoryDump(bytes(emu.block("rom")[0]), bytes(emu.block("wram")[0]), bytes(emu.block("iwram")[0]))
        try:
            live = read_live_map(dump)
            d = live.to_dict()
        except Exception as exc:
            d = {"error": str(exc)}
        d.pop("collision", None)
        d.pop("grid", None)
        self._json(d)

    # ------------------------------------------------------------ saves
    def api_post_saves_scan(self, q):
        b = self._body()
        st = self.studio
        crc = st.emu.session.crc32 or None
        rows = saves.scan(b["folder"], crc, st.rom_path.stem if st.rom_path else None)
        remember("ordner", b["folder"])
        if st.profile and b["folder"] not in st.profile.data.setdefault("spielstand_ordner", []):
            st.profile.data["spielstand_ordner"].append(b["folder"])
            st.profile.save()
        self._json({"folder": b["folder"], "rows": rows})

    def api_post_saves_hop(self, q):
        b = self._body()
        p = Path(b["path"])
        emu = self.studio.emu
        if p.suffix.lower() in saves.STATE_EXT:
            h = saves.read_state_header(p.read_bytes())
            if not h.get("state"):
                raise ApiError("kein mGBA-Zustand")
            if emu.session.crc32 and h["crc32"] != f"{emu.session.crc32:08x}":
                raise ApiError(f"Zustand gehört zu einer anderen ROM (CRC {h['crc32']})")
            emu.import_state(h["raw"], p.name)
        else:
            emu.hop_save(p)
            for c in list(self.studio.runner.on.values()):
                if c.ops and all(o.kind != "rompatch" for o in c.ops):
                    self.studio.runner.enable(c)
        self._json(emu.status())

    # ------------------------------------------------------------ cheats
    def api_get_cheats(self, q):
        self._json({"cheats": self.studio.all_cheats(), "levels": cheatmod.LEVELS,
                    "book": bool(self.studio.book)})

    def api_post_cheats_toggle(self, q):
        b = self._body()
        c = self.studio.cheat(b["id"])
        if b.get("on"):
            if c.sicherheit == "riskant" and not b.get("confirm"):
                raise ApiError("riskanter Cheat: bitte bestätigen", 428)
            self.studio.runner.enable(c, b.get("werte"))
        else:
            self.studio.runner.disable(c.id)
        self._json({"ok": True, "on": sorted(self.studio.runner.on)})

    def api_post_cheats_add(self, q):
        b = self._body()
        st = self.studio
        if not st.book:
            raise ApiError("erst ein Hack-Profil anlegen", 409)
        c = st.book.add(b.get("name", ""), b.get("code", ""), b.get("beschreibung", ""), b.get("kategorie", "Eigene"),
                        b.get("sicherheit", "riskant"), b.get("quelle", "eigene Eingabe"), b.get("format", "auto"))
        self._json(c.to_dict())

    def api_post_cheats_update(self, q):
        b = self._body()
        st = self.studio
        c = st.cheat(b["id"])
        if c.eingebaut:
            raise ApiError("eingebaute Cheats sind fest")
        for k in ("name", "beschreibung", "kategorie", "quelle"):
            if k in b:
                setattr(c, k, str(b[k])[:2000])
        if b.get("sicherheit") in cheatmod.LEVELS:
            c.sicherheit = b["sicherheit"]
        if b.get("geprueft"):
            c.geprueft = time.strftime("%Y-%m-%d") + f" auf CRC {st.identity.get('crc32', '?')}"
        st.book.save()
        self._json(c.to_dict())

    def api_post_cheats_remove(self, q):
        """Own cheats only; kept in the file under 'entfernt' (restore with cheats/restore)."""
        b, st = self._body(), self.studio
        if not st.book or b.get("id") not in st.book.cheats:
            raise ApiError("nur eigene oder importierte Cheats lassen sich entfernen", 404)
        st.runner.disable(b["id"])
        c = st.book.remove(b["id"])
        self._json({"ok": True, "id": c.id, "entfernt": len(st.book.removed)})

    def api_post_cheats_restore(self, q):
        b, st = self._body(), self.studio
        if not st.book:
            raise ApiError("erst ein Hack-Profil anlegen", 409)
        self._json(st.book.restore(b["id"]).to_dict())

    def api_get_cheats_removed(self, q):
        self._json({"entfernt": self.studio.book.removed if self.studio.book else []})

    def api_post_cheats_import(self, q):
        b = self._body()
        st = self.studio
        if not st.book:
            raise ApiError("erst ein Hack-Profil anlegen", 409)
        text, quelle = b.get("text", ""), b.get("quelle", "eingefügt")
        if b.get("url"):
            url = b["url"]
            if not url.startswith(("https://", "http://")):
                raise ApiError("nur http(s)-Links")
            req = urllib.request.Request(url, headers={"User-Agent": "glyphwerk-desk"})
            with urllib.request.urlopen(req, timeout=20) as r:  # noqa: S310 - user-given link, read as data only
                text = r.read(2 * 1024 * 1024).decode("utf-8", "replace")
            quelle = url
        self._json(st.book.import_text(text, quelle))

    def api_post_ramsearch(self, q):
        b = self._body()
        s, emu = self.studio.search, self.studio.emu
        if b.get("action") == "start":
            return self._json(s.start(emu, int(b.get("width", 1))))
        if b.get("action") == "narrow":
            v = b.get("value")
            return self._json(s.narrow(emu, b["how"], None if v in (None, "") else int(str(v), 0)))
        if b.get("action") == "cheat":
            st = self.studio
            if not st.book:
                raise ApiError("erst ein Hack-Profil anlegen", 409)
            code = s.as_cheat_code(int(b["addr"], 16), int(str(b["value"]), 0))
            c = st.book.add(b.get("name") or f"Wert {b['addr']} festhalten", code,
                            b.get("beschreibung", "aus der RAM-Suche"), "RAM-Suche", "vorsicht", "RAM-Suche", "raw")
            return self._json(c.to_dict())
        self._json(s.summary())

    # ------------------------------------------------------------ tables
    def api_get_items(self, q):
        self._json(self.studio.items())

    def api_get_items_icon_id(self, idx, q):
        st = self.studio
        rgba = tables.item_icon_rgba(st.rom, st.icons_offset(), int(idx))
        if rgba is None:
            raise ApiError("kein Bild", 404)
        self._send(200, rgba_png(24, 24, rgba), "image/png", {"Cache-Control": "max-age=3600"})

    def api_get_shops(self, q):
        self._json({"shops": self.studio.shop_places()})

    def api_get_items_herkunft(self, q):
        """Where an item comes from: shops that sell it, hidden spots, item balls and gifts."""
        st = self.studio
        idx = int(q.get("item", 0))
        w = st.world()
        shops = [{"command": s.get("command"), "ort": s.get("ort")} for s in st.shop_places()
                 if idx in (s.get("items") or [])]
        self._json({"item": idx, "laeden": shops, "orte": w["items"].get(idx, []), "karten_ok": w["ok"]})

    # ------------------------------------------------------------ world
    def api_get_maps(self, q):
        w = self.studio.world()
        self._json({"ok": w["ok"], "reason": w.get("reason", ""),
                    "tabelle": f"{w['offset']:07X}" if w.get("offset") is not None else "",
                    "maps": [m.short() for m in w["maps"]]})

    def api_get_maps_id(self, mid, q):
        w = self.studio.world()
        g, _, n = mid.partition(".")
        m = next((m for m in w["maps"] if m.group == int(g) and m.num == int(n or 0)), None)
        if not m:
            raise ApiError("keine solche Karte", 404)
        trainers = {o["id"]: tid for tid, ws in w["trainers"].items() for x in ws
                    if x["group"] == m.group and x["num"] == m.num
                    for o in m.objects if x["wo"].startswith(f"Figur {o['id']} ")}
        objs = []
        for o in m.objects:
            o = dict(o, script=f"{o['script']:07X}" if o["script"] >= 0 else "")
            if o["id"] in trainers:
                o["trainer_id"] = trainers[o["id"]]
            objs.append(o)
        signs = [dict(x, script=f"{x['script']:07X}" if x.get("script", -1) >= 0 else "") for x in m.signs]
        coords = [dict(x, script=f"{x['script']:07X}" if x["script"] >= 0 else "") for x in m.coords]
        self._json(dict(m.short(), objects_list=objs, warps_list=m.warps, coords_list=coords, signs_list=signs,
                        map_scripts=[f"{s:07X}" for s in m.map_scripts]))

    def api_post_edit(self, q):
        with self.studio.lock:
            data = self.studio.edit(self._body())
        self._json(data)

    def api_get_edits(self, q):
        self._json({"edits": self.studio.profile.edits() if self.studio.profile else []})

    def api_post_edits_undo(self, q):
        b, prof = self._body(), self.studio.need_profile()
        edits = [e for e in prof.edits() if not (e["table"] == b["table"] and str(e["index"]) == str(b["index"])
                                                 and e["field"] == b["field"])]
        prof.set_edits(edits)
        self.studio._apply_edits()
        self._json({"edits": len(edits)})

    def api_post_export_rom(self, q):
        self._json(self.studio.export_rom())

    def api_get_names(self, q):
        self._json({"kind": q.get("kind", "species"), "names": self.studio.names(q.get("kind", "species"))})

    # ------------------------------------------------------------ texts, trainers, graphics
    def _texts(self):
        return self.studio.texts()

    def api_get_text_id(self, adr, q):
        """One text for editing: as prose (no control codes) and as game text, with the line check."""
        st = self.studio
        a = int(adr, 16)
        game = st.text_now(a)
        prof = st.profile
        edited = next((e for e in (prof.edits() if prof else []) if e["table"] == "texts" and e["index"] == f"{a:07X}"), None)
        self._json({"adr": f"{a:07X}", "text": textedit.to_plain(game), "raw": game, "pruefung": textedit.check(game),
                    "original": textedit.to_plain(content.text_of(st.rom, a)[0]), "bearbeitet": bool(edited),
                    "profil": bool(prof)})

    def api_get_agent_text(self, q):
        st = self.studio
        token = q.get("address", "")
        if not agent_exchange.ADDRESS.fullmatch(token):
            raise ApiError("Ungültige Adresse")
        address = int(token, 16)
        with st.lock:
            entry = next((row for row in st.texts() if row["adr"] == address), None)
            if entry is None:
                raise ApiError("Text unbekannt", 404)
            raw = agent_exchange.current(st, address, entry, agent_exchange.edits_by_address(st))
            self._json({"address": f"{address:07X}", "text": agent_exchange.plain(raw), "raw": raw,
                        "before_sha256": agent_exchange.digest(raw), "check": textedit.check(raw)})

    def api_get_agent_texts(self, q):
        st = self.studio
        start = max(0, int(q.get("ab", 0)))
        count = max(1, min(100, int(q.get("n", 25))))
        needle = q.get("q", "").casefold()
        with st.lock:
            edits = agent_exchange.edits_by_address(st)
            rows, hits = [], 0
            for entry in st.texts():
                address = entry["adr"]
                label = f"{address:07X}"
                raw = agent_exchange.current(st, address, entry, edits)
                readable = agent_exchange.plain(raw)
                if needle not in readable.casefold() and needle != label.casefold():
                    continue
                hits += 1
                if hits > start and len(rows) < count:
                    rows.append({"address": label, "text": readable, "before_sha256": agent_exchange.digest(raw)})
        self._json({"hits": hits, "rows": rows})

    def api_post_agent_preview(self, q):
        body = self._body()
        token, text = body.get("adr", ""), body.get("text", "")
        if not isinstance(text, str) or len(text) > 4000:
            raise ApiError("Text muss aus höchstens 4.000 Zeichen bestehen")
        if token:
            if not isinstance(token, str) or not agent_exchange.ADDRESS.fullmatch(token):
                raise ApiError("Ungültige Adresse")
            st = self.studio
            address = int(token, 16)
            with st.lock:
                entry = next((row for row in st.texts() if row["adr"] == address), None)
                if entry is None:
                    raise ApiError("Text unbekannt", 404)
                before = agent_exchange.current(st, address, entry, agent_exchange.edits_by_address(st))
            game = textedit.from_plain(text, before)
            keeps_controls = agent_exchange.protected(pcs_encode(game)[0]) == agent_exchange.protected(pcs_encode(before)[0])
        else:
            game, keeps_controls = textedit.layout(text), None
        self._json({"raw": game, "text": agent_exchange.plain(game), "pruefung": textedit.check(game),
                    "controls_preserved": keeps_controls, "hex": pcs_encode(game)[0].hex() + "ff"})

    def api_get_agent_items(self, q):
        rows = self.studio.items()["rows"]
        start = max(0, int(q.get("offset", 0)))
        count = max(1, min(100, int(q.get("limit", 25))))
        self._json({"rows": rows[start:start + count], "total": len(rows)})

    def api_get_agent_trace(self, q):
        st = self.studio
        with st.lock:
            active = st.trace is not None and "spur" in st.emu.frame_hooks
            self._json(st.trace.state(st.emu) if active else {"aktiv": False})

    def api_get_agent_saves(self, q):
        st = self.studio
        profile = st.need_profile()
        rows = []
        for folder in profile.data.get("spielstand_ordner", []):
            if Path(folder).is_dir():
                for row in saves.scan(folder, st.emu.session.crc32 or None):
                    rows.append({k: row[k] for k in ("name", "kind", "fits", "size")})
        self._json({"rows": rows[:100], "total": len(rows)})

    def api_get_agent_export(self, q):
        with self.studio.lock:
            data = agent_exchange.export_zip(self.studio)
        self._send(200, data, "application/zip", {"Content-Disposition": 'attachment; filename="glyphwerk-texts.zip"'})

    def api_post_agent_propose(self, q):
        with self.studio.lock:
            self._json({"pending": self.studio.agent_proposals.stage(self.studio, [self._body()])}, 202)

    def api_post_agent_import(self, q):
        pin, rows = agent_exchange.import_zip(self._raw_body())
        with self.studio.lock:
            self._json({"pending": self.studio.agent_proposals.stage(self.studio, rows, pin)}, 202)

    def api_get_agent_review(self, q):
        with self.studio.lock:
            self._json({"pending": list(self.studio.agent_proposals.pending.values())})

    def api_post_agent_decide(self, q):
        b = self._body()
        if type(b.get("approve")) is not bool:
            raise ApiError("Explizite Entscheidung fehlt")
        with self.studio.lock:
            self.studio.agent_proposals.decide(self.studio, b["id"], b["approve"])
        self._json({"ok": True})

    def api_post_text_vorschau(self, q):
        b = self._body()
        if b.get("raw") is not None:
            game = b["raw"]
        elif b.get("adr"):
            game = textedit.from_plain(b.get("text", ""), self.studio.text_now(int(b["adr"], 16)))
        else:
            game = textedit.layout(b.get("text", ""))
        self._json({"raw": game, "text": textedit.to_plain(game), "pruefung": textedit.check(game),
                    "hex": pcs_encode(game)[0].hex() + "ff"})

    def api_post_emu_replay(self, q):
        """Back to just before a scene and press A once, so the edited text shows at once."""
        self._json(self.studio.replay(self._body()))

    def api_get_spur(self, q):
        self._json(self.studio.live_trace())

    def _frlg_only(self):
        """Flags sit at FireRed/LeafGreen addresses; on other bases (Emerald, Ruby) they would hit foreign memory."""
        st = self.studio
        if not st.emu.core:
            raise ApiError("das Spiel läuft nicht", 409)
        code = bytes(st.rom[0xAC:0xAF]) if st.rom else b""
        if code not in (b"BPR", b"BPG"):
            raise ApiError(f"Flags kennt das Studio bisher nur auf FireRed-/LeafGreen-Basis (auch CFRU); "
                           f"diese ROM meldet „{code.decode('latin-1')}“", 409)

    def api_get_flags(self, q):
        """All story flags of the running game (FireRed/CFRU save layout) plus the badge flags."""
        st = self.studio
        self._frlg_only()
        f = trace.read_flags(st.emu)
        if f is None:
            raise ApiError("noch kein Spielstand geladen (Titelbild?)", 409)
        badges = [{"nr": i + 1, "flag": f"0x{trace.BADGE_FLAG + i:04X}",
                   "an": bool(f[(trace.BADGE_FLAG + i) // 8] >> ((trace.BADGE_FLAG + i) % 8) & 1)} for i in range(8)]
        self._json({"hex": f.hex(), "anzahl": len(f) * 8, "gesetzt": sum(bin(b).count("1") for b in f),
                    "orden": badges, "layout": "FireRed/CFRU: SaveBlock1 +0xEE0"})

    def api_post_flags(self, q):
        self._frlg_only()
        b = self._body()
        flags = b["flags"] if "flags" in b else [b["flag"]]
        for fl in flags:
            trace.set_flag(self.studio.emu, int(str(fl), 0), bool(b.get("an", True)))
        self._json({"ok": True, "n": len(flags)})

    def api_post_spur_stop(self, q):
        self.studio.stop_trace()
        self._json({"ok": True})

    def api_get_texts(self, q):
        st = self.studio
        texts = self._texts()
        other = None
        if q.get("vergleich"):
            p = Path(q["vergleich"])
            key = "other:" + str(p)
            if key not in st.cache:
                ob = p.read_bytes()
                st.cache[key] = (ob, content.pair(texts, ob))
            other = st.cache[key]
        needle = (q.get("q") or "").casefold()
        start, n = int(q.get("ab", 0)), min(int(q.get("n", 100)), 500)
        rows, hits = [], 0
        for t in texts:
            s, raw = content.text_of(st.rom, t["adr"], t["ende"])
            o = ""
            if other and t["adr"] in other[1]:
                o = content.text_of(other[0], other[1][t["adr"]])[0]
            if needle and needle not in s.casefold() and needle not in o.casefold() and needle != f"{t['adr']:07x}":
                continue
            hits += 1
            if hits <= start or len(rows) >= n:
                continue
            rows.append({"adr": f"{t['adr']:07X}", "text": s, "raw": raw.hex(), "zeiger": t["n_zeiger"], "original": o})
        self._json({"total": len(texts), "hits": hits, "rows": rows})

    def api_get_font(self, q):
        """The dialogue font of the ROM (FireRed layout) as 16x16 PNG atlas plus widths."""
        st = self.studio
        st.need_rom()
        found = None
        for g_off, w_off in ((0x1FF300, 0x207300), (0x1FF370, 0x207370)):  # FireRed 1.0, 1.1
            w = st.rom[w_off:w_off + 256]
            if len(w) == 256 and sum(1 for v in w if 2 <= v <= 10) > 150:
                found = g_off
                break
        if found is None:
            raise ApiError("Schrift nicht an der FireRed-Adresse", 404)
        glyphs = found
        pal = [(0, 0, 0, 0), (64, 64, 72, 255), (200, 200, 192, 255), (248, 248, 248, 0)]
        W = H = 256
        out = bytearray(W * H * 4)
        for g in range(256):
            base = glyphs + g * 64
            gx, gy = (g % 16) * 16, (g // 16) * 16
            for y in range(16):
                for x in range(16):
                    o = base + ((y >> 3) * 2 + (x >> 3)) * 16 + (y & 7) * 2
                    b = st.rom[o + 1] if (x & 7) < 4 else st.rom[o]
                    v = (b >> (6 - 2 * (x & 3))) & 3
                    p = ((gy + y) * W + gx + x) * 4
                    out[p:p + 4] = bytes(pal[v])
        import base64
        self._json({"png": base64.b64encode(rgba_png(W, H, bytes(out))).decode(), "widths": list(w)})

    def api_get_trainers(self, q):
        st = self.studio
        st.need_rom()
        if "trainers" not in st.cache:
            t = content.find_trainers(st.rom)
            rows = content.read_trainers(st.rom, t) if t["ok"] else []
            places = st.world()["trainers"]
            for r in rows:
                r["orte"] = places.get(r["id"], [])
            st.cache["trainers"] = {"table": {k: v for k, v in t.items() if k != "classes"}, "rows": rows}
        if q.get("paged"):
            start = max(0, int(q.get("ab", 0)))
            count = max(1, min(100, int(q.get("n", 25))))
            needle = q.get("q", "").casefold()
            rows = [r for r in st.cache["trainers"]["rows"]
                    if not needle or needle in str(r.get("name", "")).casefold() or needle == str(r["id"])]
            self._json({"rows": rows[start:start + count], "total": len(rows)})
        else:
            self._json(st.cache["trainers"])

    def _pics(self, kind: str) -> dict:
        st = self.studio
        st.need_rom()
        if "sprite_runs" not in st.cache:
            st.cache["sprite_runs"] = content.sprite_tables(st.rom)
        key = "pics_" + kind
        if key not in st.cache:
            if kind == "mons":
                st.cache[key] = content.pick_tables(st.cache["sprite_runs"], 0, longest=True)
            else:
                t = content.find_trainers(st.rom)
                rows = content.read_trainers(st.rom, t) if t["ok"] else []
                need = max((r["pic"] for r in rows), default=0) + 1
                st.cache[key] = content.pick_tables(st.cache["sprite_runs"], need)
        return st.cache[key]

    def _send_pic(self, kind: str, idx: str):
        w, h, rgba = content.pic_png(self.studio.rom, self._pics(kind), int(idx))
        self._send(200, rgba_png(w, h, rgba), "image/png", {"Cache-Control": "max-age=3600"})

    def api_get_trainers_pic_id(self, idx, q):
        self._send_pic("trainers", idx)

    def api_get_mons_pic_id(self, idx, q):
        self._send_pic("mons", idx)

    def api_get_gfx(self, q):
        st = self.studio
        st.need_rom()
        if "gfx" not in st.cache:
            st.cache["gfx"] = content.scan_lz(st.rom)
        rows = st.cache["gfx"]
        start, n = int(q.get("ab", 0)), min(int(q.get("n", 120)), 600)
        if q.get("off"):  # jump to the first graphic at or after this ROM offset
            want = int(q["off"], 16)
            start = next((i for i, r in enumerate(rows) if r["offset"] >= want), len(rows))
        self._json({"total": len(rows), "ab": start, "rows": rows[start:start + n]})

    def api_get_gfx_png_id(self, off, q):
        from glyphwerk.gfx.lz77 import decompress_lz77
        st = self.studio
        data, _ = decompress_lz77(st.rom, int(off, 16))
        pal = content.palette_at(st.rom, int(q["pal"], 16)) if q.get("pal") else None
        w, h, rgba = content.render_tiles(data[:0x8000], int(q.get("w", 16)), pal)
        self._send(200, rgba_png(w, h, rgba), "image/png", {"Cache-Control": "max-age=3600"})

    # ------------------------------------------------------------ PokeAPI
    def api_post_pokeapi_fetch(self, q):
        out = {}
        for k in pokeapi.FILES:
            out[k] = str(pokeapi.fetch(k))
        self._json({"ok": True, "files": out})

    def api_get_pokeapi_check(self, q):
        kind = q.get("kind", "items")
        self._json(pokeapi.check(kind, self.studio.names(kind), q.get("lang", "de")))

    def api_get_pokeapi_glossary(self, q):
        self._send(200, pokeapi.export_glossary(q.get("lang", "de")).encode("utf-8"), "text/csv; charset=utf-8")

    # ------------------------------------------------------------ profiles
    def api_get_profiles(self, q):
        self._json({"profiles": [p.to_dict() for p in hackprofile.all_profiles()]})

    def api_post_profiles_create(self, q):
        b, st = self._body(), self.studio
        st.need_rom()
        p = hackprofile.create(b.get("name") or st.identity["title"], st.identity, b.get("basis", ""),
                               b.get("sprache", ""), b.get("linie", ""))
        st.profile, st.language = hackprofile.find_for(st.identity)
        st.book = cheatmod.CheatBook(p.folder / "cheats.json")
        self._json(p.to_dict())

    def api_post_profiles_language(self, q):
        """Add a language profile: the loaded ROM, or another ROM file (e.g. the English original)."""
        b, st = self._body(), self.studio
        prof = hackprofile.get(b["id"]) if b.get("id") else st.need_profile()
        ident = hackprofile.rom_identity(b["rom"]) if b.get("rom") else st.identity
        lp = hackprofile.add_language(prof, ident, b.get("sprache", "?"), b.get("linie", ""))
        if st.identity and st.identity["crc32"] == ident["crc32"]:
            st.profile, st.language = hackprofile.find_for(st.identity)
            st.book = cheatmod.CheatBook(st.profile.folder / "cheats.json")
        self._json(lp)

    def api_post_profiles_update(self, q):
        b = self._body()
        prof = hackprofile.get(b["id"])
        for k in ("name", "notizen", "spielprofil", "basis"):
            if k in b:
                prof.data[k] = str(b[k])[:5000]
        prof.save()
        self._json(prof.to_dict())

    # ------------------------------------------------------------ Spielwerk lanes
    def api_post_lanes_start(self, q):
        b, st = self._body(), self.studio
        if not st.rom_path or st.emu.core is None:
            raise ApiError("erst ein Spiel starten", 409)
        with st.emu.lock:
            state = bytes(st.emu.core.save_raw_state())
        # the running copy (with the values a template was switched on with), else the stored cheat
        cheats = [st.runner.on.get(cid) or st.cheat(cid) for cid in b.get("cheats", []) if cid]
        self._json({"lanes": st.lanes.start(st.rom_path, state, int(b.get("n", 1)), cheats)})

    def api_post_lanes_stop(self, q):
        self.studio.lanes.stop_all()
        self._json({"lanes": self.studio.lanes.summary()})

    def api_get_lanes(self, q):
        self._json({"lanes": self.studio.lanes.summary()})

    def api_get_lanes_bild_id(self, lid, q):
        f = self.studio.lanes.frame(int(lid))
        if not f:
            raise ApiError("keine Spur", 404)
        self._send(200, rgbx_to_png(f, 240, 160), "image/png")


# ---------------------------------------------------------------- start
def find_browser() -> str | None:
    cands = []
    for env in ("PROGRAMFILES(X86)", "PROGRAMFILES", "LOCALAPPDATA"):
        base = os.environ.get(env)
        if base:
            cands += [Path(base) / "Microsoft/Edge/Application/msedge.exe", Path(base) / "Google/Chrome/Application/chrome.exe"]
    for c in cands:
        if c.exists():
            return str(c)
    for name in ("microsoft-edge", "google-chrome", "chromium", "chromium-browser"):
        if shutil.which(name):
            return shutil.which(name)
    return None


def open_window(url: str) -> subprocess.Popen | None:
    b = find_browser()
    if not b:
        import webbrowser
        webbrowser.open(url)
        return None
    profile = hackprofile.home() / "desk" / "fenster"
    profile.mkdir(parents=True, exist_ok=True)
    return subprocess.Popen([b, f"--app={url}", f"--user-data-dir={profile}", "--window-size=1440,920",
                             "--no-first-run", "--no-default-browser-check", "--disable-features=Translate"])


def serve(rom: str | None = None, port: int = 0, window: bool = True, save: str | None = None,
          *, agent_api: bool = False) -> None:
    studio = Studio()
    sitzung = secrets.token_urlsafe(24)
    key = secrets.token_urlsafe(32) if agent_api else None
    handler = type("H", (Handler,), {"studio": studio, "sitzung": sitzung, "agent_key": key})
    httpd = ThreadingHTTPServer(("127.0.0.1", port), handler)
    httpd.daemon_threads = True
    url = f"http://127.0.0.1:{httpd.server_address[1]}/"
    if key:
        connection = hackprofile.home() / "desk" / "agent.json"
        connection.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        pending = connection.with_name(f"agent-{secrets.token_hex(8)}.tmp")
        with os.fdopen(os.open(pending, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w", encoding="utf-8") as file:
            json.dump({"port": httpd.server_address[1], "key": key}, file)
        pending.replace(connection)
    if not rom:  # pick up where the last session ended
        last = recent().get("roms") or []
        rom = next((r for r in last if Path(r).is_file()), None)
    if rom:
        try:
            studio.open_rom(rom, save)
        except Exception as exc:  # the window still opens and shows the error
            studio.emu.error = str(exc)
    print(f"Glyphwerk Studio: {url}", flush=True)
    proc = open_window(url) if window else None
    if proc is not None:
        def watch():
            proc.wait()
            # Edge hands the window to an already running process and exits at once; only stop when a real
            # window closed (it ran for more than a few seconds)
            if time.time() - started > 5:
                httpd.shutdown()
        started = time.time()
        threading.Thread(target=watch, daemon=True).start()
    try:
        httpd.serve_forever(poll_interval=0.3)
    finally:
        studio.lanes.stop_all()
        studio.emu.stop()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="glyphwerk desk", description="Glyphwerk Studio (desktop)")
    ap.add_argument("--rom")
    ap.add_argument("--save")
    ap.add_argument("--port", type=int, default=0)
    ap.add_argument("--no-window", action="store_true")
    ap.add_argument("--agent-api", action="store_true", help="Lokale, eingeschränkte Agentenschnittstelle aktivieren")
    a = ap.parse_args(argv)
    serve(a.rom, a.port, not a.no_window, a.save, agent_api=a.agent_api)
    return 0


if __name__ == "__main__":
    sys.exit(main())
