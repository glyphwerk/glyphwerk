"""The studio in the browser: ``glyphwerk studio open`` serves one atlas on 127.0.0.1 only.

Same protection as the review app: a random session token in the page, a local Host header, JSON only,
no external resources. One thread, so one SQLite connection serves every request in order.
"""

from __future__ import annotations

import html
import json
import secrets
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from glyphwerk.atlas import AtlasError
from glyphwerk.studio.core import Studio, StudioError

_MAX_BODY = 256 * 1024


class Exports:
    """Writes export files into one folder. Never overwrites: each export gets a new name."""

    def __init__(self, folder: str | Path, rom_path: str | Path | None = None):
        self.folder = Path(folder)
        self.rom_path = Path(rom_path) if rom_path else None

    def _new(self, stem: str, suffix: str) -> Path:
        self.folder.mkdir(parents=True, exist_ok=True)
        for number in range(1, 10000):
            path = self.folder / f"{stem}_{number:03d}{suffix}"
            if not path.exists():
                return path
        raise StudioError(f"too many exports named {stem} in {self.folder}")

    def write(self, studio: Studio, kind: str, scope: str = "edited") -> dict:
        if kind == "exchange":
            if not studio.stats()["shared"]:
                raise StudioError("nothing shared yet: share texts before exporting a package")
            package = studio.export_exchange(mark=False)
            path = self._new(f"exchange_{studio.project}", ".json")
            _write_new(path, package)
            studio.mark_exported(package)  # only once the file exists
            return {"kind": kind, "path": str(path), "rows": len(package["rows"])}
        if kind == "catalog":
            catalog, manifest = studio.export_catalog(scope)
            if not catalog["entries"]:
                raise StudioError(f"nothing to export: no {scope} texts with a target")
            path = self._new(f"catalog_{scope}", ".json")
            _write_new(path, catalog)
            mpath = path.with_name(path.stem + ".manifest.json")
            _write_new(mpath, manifest)
            return {"kind": kind, "path": str(path), "manifest": str(mpath), "entries": len(catalog["entries"])}
        if kind == "ops":
            if self.rom_path is None:
                raise StudioError("start the studio with --rom to export operations")
            path = self._new(f"ops_{scope}", ".json")
            result = studio.export_operations(self.rom_path.read_bytes(), scope=scope, name=path.name)
            _write_new(path, result["operations"])
            return {"kind": kind, "path": str(path), **result["report"]}
        if kind == "style-pairs":
            pairs = studio.style_pairs()
            path = self._new("style_pairs", ".jsonl")
            with path.open("x", encoding="utf-8", newline="\n") as handle:
                for pair in pairs:
                    handle.write(json.dumps(pair, ensure_ascii=False) + "\n")
            return {"kind": kind, "path": str(path), "pairs": len(pairs)}
        raise StudioError("export kind must be exchange, catalog, ops or style-pairs")


def _write_new(path: Path, data: object) -> None:
    with path.open("x", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def make_handler(studio: Studio, exports: Exports, token: str) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        server_version = "glyphwerk-studio"

        def log_message(self, *_args) -> None:
            return

        def _send(self, status: int, body: bytes, content_type: str) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy",
                             "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
                             "connect-src 'self'; base-uri 'none'; form-action 'none'")
            self.end_headers()
            self.wfile.write(body)

        def _json(self, status: int, data: object) -> None:
            self._send(status, json.dumps(data, ensure_ascii=False).encode("utf-8"), "application/json")

        def _host_ok(self) -> bool:
            port = self.server.server_port
            return self.headers.get("Host", "") in {f"127.0.0.1:{port}", f"localhost:{port}"}

        def do_GET(self) -> None:  # noqa: N802
            if not self._host_ok():
                return self._json(403, {"error": "local access only"})
            url = urlsplit(self.path)
            if url.path == "/":
                return self._send(200, page(token, studio).encode("utf-8"), "text/html; charset=utf-8")
            if self.headers.get("X-Glyphwerk-Token") != token:
                return self._json(403, {"error": "missing session token"})
            query = {k: v[-1] for k, v in parse_qs(url.query).items()}
            try:
                if url.path == "/api/texts":
                    return self._json(200, studio.texts(view=query.get("view", "all"), q=query.get("q") or None,
                                                        offset=int(query.get("offset", 0))))
                if url.path == "/api/text":
                    return self._json(200, studio.text(int(query.get("id", ""))))
                if url.path == "/api/stats":
                    return self._json(200, studio.stats())
                if url.path == "/api/inbox":
                    return self._json(200, studio.inbox())
            except (StudioError, AtlasError, ValueError) as exc:
                return self._json(400, {"error": str(exc)})
            return self._json(404, {"error": "not found"})

        def do_POST(self) -> None:  # noqa: N802
            if not self._host_ok() or self.headers.get("X-Glyphwerk-Token") != token:
                return self._json(403, {"error": "local access with session token only"})
            if self.headers.get("Content-Type", "").split(";")[0] != "application/json":
                return self._json(415, {"error": "JSON only"})
            length = int(self.headers.get("Content-Length") or 0)
            if length <= 0 or length > _MAX_BODY:
                return self._json(413, {"error": "body size"})
            try:
                body = json.loads(self.rfile.read(length).decode("utf-8"))
                if not isinstance(body, dict):
                    raise StudioError("body must be an object")
                path = urlsplit(self.path).path
                if path == "/api/check":
                    return self._json(200, studio.check(body.get("id"), body.get("target")))
                if path == "/api/save":
                    return self._json(200, studio.save(body.get("id"), body.get("target"), base=body.get("base"),
                                                       machine=bool(body.get("machine"))))
                if path == "/api/approve":
                    return self._json(200, studio.approve(body.get("id")))
                if path == "/api/share":
                    ids = body.get("ids")
                    if not isinstance(ids, list):
                        raise StudioError("ids must be a list")
                    return self._json(200, {"changed": studio.share(ids, shared=bool(body.get("shared", True)))})
                if path == "/api/decide":
                    return self._json(200, studio.decide(body.get("edit"), accept=bool(body.get("accept"))))
                if path == "/api/export":
                    return self._json(200, exports.write(studio, str(body.get("kind")), str(body.get("scope") or
                                                                                            "edited")))
            except (StudioError, AtlasError, ValueError, KeyError, OSError) as exc:
                return self._json(400, {"error": str(exc).strip("'\"")})
            return self._json(404, {"error": "not found"})

    return Handler


def serve(studio: Studio, exports: Exports, *, port: int = 8766, open_browser: bool = False) -> None:
    session_key = secrets.token_urlsafe(24)  # random per run, not a credential
    server = HTTPServer(("127.0.0.1", port), make_handler(studio, exports, session_key))
    url = f"http://127.0.0.1:{server.server_port}/"
    print(json.dumps({"ok": True, "url": url, "atlas": str(studio.path), "rom": studio.rom_label,
                      "user": studio.user, "exports": str(exports.folder)}), flush=True)
    if open_browser:
        import webbrowser
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


def page(token: str, studio: Studio) -> str:
    title = f"Studio · {studio.project} · {studio.rom_label}"
    return (_PAGE.replace("__TITLE__", html.escape(title))
            .replace("__TOKEN__", _script_json(token))
            .replace("__USER__", _script_json(studio.user)))


def _script_json(value: object) -> str:
    """JSON that is safe inside a <script> block: ``</`` cannot close the element."""
    return json.dumps(value).replace("</", "<\\/")


_PAGE = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>__TITLE__</title>
<style>
:root{--bg:#f7f6f2;--card:#fff;--ink:#1c1b18;--mute:#6a655c;--line:#dedad1;--accent:#0f6b4f;--err:#b42318;
--warn:#a15c07;--ai:#5b3fb5}
@media (prefers-color-scheme:dark){:root{--bg:#131311;--card:#1c1c19;--ink:#efece5;--mute:#a29d93;--line:#34322d;
--accent:#5cc79c;--err:#ff8a7a;--warn:#f2b45a;--ai:#b5a4ff}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.45 system-ui,sans-serif}
header{position:sticky;top:0;background:var(--bg);border-bottom:1px solid var(--line);padding:.7rem max(4vw,16px);
z-index:1}h1{font-size:1.3rem;margin:0 0 .3rem}.row{display:flex;flex-wrap:wrap;gap:.5rem;align-items:center}
.sum{color:var(--mute);font-size:.92rem}main{max-width:1050px;margin:0 auto;padding:1rem max(4vw,16px) 4rem}
select,input,textarea,button{font:inherit;color:inherit}select,input{padding:.3rem .5rem;border:1px solid var(--line);
border-radius:6px;background:var(--card)}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:.9rem 1rem;margin:0 0 .9rem}
.card h2{font-size:.9rem;margin:0 0 .35rem;font-family:ui-monospace,monospace;overflow-wrap:anywhere;font-weight:600}
.ctx{color:var(--mute);font-size:.88rem;margin:0 0 .45rem}.src{white-space:pre-wrap;background:var(--bg);
padding:.45rem .6rem;border-radius:6px;margin:0 0 .45rem;overflow-wrap:anywhere}
textarea{width:100%;min-height:4.2em;padding:.45rem .6rem;border:1px solid var(--line);border-radius:6px;
background:var(--card);resize:vertical}
ul.f{margin:.35rem 0;padding-left:1.1rem;font-size:.9rem}li.error{color:var(--err)}li.warning{color:var(--warn)}
.tag{display:inline-block;font-size:.76rem;padding:.02rem .45rem;border-radius:999px;border:1px solid currentColor;
margin-left:.3rem;font-family:system-ui,sans-serif;font-weight:400}
.tag.ai{color:var(--ai)}.tag.ok{color:var(--accent)}.tag.sh{color:var(--mute)}
button{border:1px solid var(--line);background:var(--card);border-radius:6px;padding:.3rem .75rem;cursor:pointer}
button.primary{background:var(--accent);border-color:var(--accent);color:#fff}button:disabled{opacity:.5}
.meta{color:var(--mute);font-size:.84rem;margin:.2rem 0}.msg{font-size:.88rem;margin-left:.3rem}
.diff{display:grid;grid-template-columns:1fr 1fr;gap:.5rem}.diff div{white-space:pre-wrap;background:var(--bg);
padding:.4rem .55rem;border-radius:6px;overflow-wrap:anywhere}
</style></head><body>
<header><h1>__TITLE__</h1>
<div class="row"><span class="sum" id="sum">Loading…</span></div>
<div class="row"><label>Show <select id="view"><option value="all">All</option><option value="todo">Untranslated</option>
<option value="ai">AI drafts</option><option value="errors">With errors</option><option value="edited">Edited here</option>
<option value="shared">Shared</option><option value="inbox">Inbox</option></select></label>
<input id="q" type="search" placeholder="Search key, text, place, speaker">
<button id="prev">◀</button><span class="sum" id="pos"></span><button id="next">▶</button>
<span style="flex:1"></span>
<select id="scope" aria-label="Export scope"><option value="edited">edited</option><option value="shared">shared</option>
<option value="translated">all translated</option></select>
<button data-x="exchange">Export package</button><button data-x="ops">Export ops</button>
<button data-x="catalog">Export catalog</button><button data-x="style-pairs">Style pairs</button>
<span class="msg" id="xmsg"></span></div></header>
<main id="list"></main>
<script>
const TOKEN=__TOKEN__,ME=__USER__,PAGE=100;
const H={"Content-Type":"application/json","X-Glyphwerk-Token":TOKEN};
let offset=0,total=null;
const $=id=>document.getElementById(id);
const el=(t,c,x)=>{const n=document.createElement(t);if(c)n.className=c;if(x!=null)n.textContent=x;return n};
const show=s=>(s||"").replaceAll("\\\\n","\\n");
async function api(path,body){const r=await fetch(path,body?{method:"POST",headers:H,body:JSON.stringify(body)}
 :{headers:H});const d=await r.json();if(!r.ok)throw new Error(d.error||r.status);return d}
function findings(ul,list){ul.replaceChildren(...list.map(f=>el("li",f.severity,f.code+": "+f.message)))}
function context(e){return (e.context||[]).map(c=>[c.map_name||c.map_key,c.place,c.event,c.speaker&&("speaker "+
 c.speaker),c.note].filter(Boolean).join(" · ")).filter(Boolean)}
function card(e){
 const c=el("section","card"),h=el("h2",null,(e.key||"")+" "+e.address);
 if(e.machine)h.append(el("span","tag ai","AI"));
 if(e.status==="reviewed"||e.status==="final")h.append(el("span","tag ok",e.status));
 if(e.shared)h.append(el("span","tag sh","shared"));
 c.append(h);
 for(const line of context(e))c.append(el("p","ctx",line));
 const info=[e.window&&("window "+e.window),e.max_bytes&&(e.max_bytes+" bytes in place"),e.category].filter(Boolean);
 if(info.length)c.append(el("p","meta",info.join(" · ")));
 c.append(el("div","src",show(e.source)));
 const ta=el("textarea");ta.value=show(e.target);ta.setAttribute("aria-label","Target "+e.address);c.append(ta);
 const ul=el("ul","f");findings(ul,e.findings);c.append(ul);
 const row=el("div","row"),save=el("button","primary","Save"),ok=el("button",null,"Approve"),
  sh=el("button",null,e.shared?"Unshare":"Share"),hist=el("button",null,"History"),msg=el("span","msg");
 row.append(save,ok,sh,hist,msg);c.append(row);
 const box=el("div");c.append(box);
 let t;ta.addEventListener("input",()=>{clearTimeout(t);t=setTimeout(async()=>{try{findings(ul,
  await api("/api/check",{id:e.id,target:ta.value}))}catch(x){msg.textContent=x.message}},250)});
 const redo=n=>{c.replaceWith(card(n));stats()};
 save.onclick=async()=>{msg.textContent="";try{const r=await api("/api/save",{id:e.id,target:ta.value,base:show(e.target)});
  if(r.conflict){msg.textContent="Changed meanwhile: your text is in the inbox as a suggestion."}
  redo(r.card)}catch(x){msg.textContent=x.message}};
 ok.onclick=async()=>{try{redo(await api("/api/approve",{id:e.id}))}catch(x){msg.textContent=x.message}};
 sh.onclick=async()=>{try{await api("/api/share",{ids:[e.id],shared:!e.shared});
  redo(await api("/api/text?id="+e.id))}catch(x){msg.textContent=x.message}};
 hist.onclick=async()=>{const d=await api("/api/text?id="+e.id);box.replaceChildren(...(d.history||[]).map(h=>
  el("p","meta",h.created_at+" · "+h.action+" ("+h.state+") by "+h.author+(h.machine?" [AI]":"")+": "+show(h.target))));
  if(!(d.history||[]).length)box.replaceChildren(el("p","meta","No studio edits yet."))};
 return c}
function inboxCard(s){
 const c=el("section","card");c.append(el("h2",null,s.address+" · from "+s.author+(s.machine?" [AI]":"")+
  (s.package?" · "+s.package:"")));
 c.append(el("div","src",show(s.source)));
 const d=el("div","diff");d.append(el("div",null,"now: "+show(s.current)),el("div",null,"proposed: "+show(s.proposed)));
 c.append(d);if(s.stale)c.append(el("p","meta","The text changed after this suggestion was made."));
 const row=el("div","row"),a=el("button","primary","Take over"),r=el("button",null,"Reject"),msg=el("span","msg");
 row.append(a,r,msg);c.append(row);
 const go=async accept=>{try{await api("/api/decide",{edit:s.edit,accept});load()}catch(x){msg.textContent=x.message}};
 a.onclick=()=>go(true);r.onclick=()=>go(false);return c}
async function load(){
 const view=$("view").value,list=$("list");
 try{if(view==="inbox"){const items=await api("/api/inbox");total=items.length;
   list.replaceChildren(...(items.length?items.map(inboxCard):[el("p","sum","The inbox is empty.")]));$("pos").textContent="";}
  else{const d=await api("/api/texts?view="+view+"&offset="+offset+"&q="+encodeURIComponent($("q").value));
   total=d.total;list.replaceChildren(...(d.cards.length?d.cards.map(card):[el("p","sum","Nothing here.")]));
   $("pos").textContent=(offset+1)+"–"+(offset+d.cards.length)+(total!=null?" of "+total:"");}
 }catch(x){list.replaceChildren(el("p","sum",x.message))}
 stats()}
async function stats(){const s=await api("/api/stats");$("sum").textContent=s.user+" · "+s.translated+"/"+s.texts+
 " translated · "+s.reviewed+" reviewed · "+s.ai_marked+" AI · "+s.edited+" edited here · "+s.shared+" shared · "+
 s.inbox+" in inbox"}
$("view").onchange=()=>{offset=0;load()};let qt;$("q").oninput=()=>{clearTimeout(qt);qt=setTimeout(()=>{offset=0;load()},300)};
$("prev").onclick=()=>{offset=Math.max(0,offset-PAGE);load()};
$("next").onclick=()=>{if(total==null||offset+PAGE<total){offset+=PAGE;load()}};
for(const b of document.querySelectorAll("button[data-x]"))b.onclick=async()=>{$("xmsg").textContent="…";
 try{const r=await api("/api/export",{kind:b.dataset.x,scope:$("scope").value});$("xmsg").textContent=
  "Written: "+r.path}catch(x){$("xmsg").textContent=x.message}};
load();
</script></body></html>
"""
