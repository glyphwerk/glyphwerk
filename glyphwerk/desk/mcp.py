"""Local glyphwerk-mcp server. Transport is newline-delimited JSON-RPC on stdio."""

import argparse
import base64
import http.client
import json
import sys
from pathlib import Path
from urllib.parse import urlencode

from glyphwerk.desk.hackprofile import home

VERSIONS = {"2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25"}
MAX_MESSAGE = 1_000_000
TEXT = {"type": "string", "maxLength": 4000}
ADDRESS = {"type": "string", "pattern": "^[0-9A-Fa-f]{1,7}$"}
PAGE = {"type": "integer", "minimum": 0}
LIMIT = {"type": "integer", "minimum": 1, "maximum": 100}
SEARCH = {"q": TEXT, "ab": PAGE, "n": LIMIT}
TOOLS = {
    "search_texts": ("GET", "texts", "Search pointed-at texts", SEARCH, []),
    "read_text": ("GET", "text", "Read one text and its current version hash", {"address": ADDRESS}, ["address"]),
    "preview_text": ("POST", "preview", "Lay out and check the new plain text",
                     {"adr": ADDRESS, "text": TEXT}, ["adr", "text"]),
    "propose_text": ("POST", "propose", "Queue a proposal for human approval in Studio",
                     {"address": ADDRESS, "before_sha256": {"type": "string", "pattern": "^[a-f0-9]{64}$"},
                      "text": TEXT}, ["address", "before_sha256", "text"]),
    "trainers": ("GET", "trainers", "Read a page of trainers", SEARCH, []),
    "items": ("GET", "items", "Read a page of items", {"offset": PAGE, "limit": LIMIT}, []),
    "maps": ("GET", "maps", "List known maps", {}, []),
    "read_map": ("GET", "map", "Inspect a map by its group.number ID", {"id": TEXT}, ["id"]),
    "trace": ("GET", "trace", "Read the trace if enabled in Studio", {}, []),
    "flags": ("GET", "flags", "Read story flags from the running game", {}, []),
    "saves": ("GET", "saves", "List saves from folders configured in Studio", {}, []),
    "screenshot": ("GET", "screenshot", "Read the current 240×160 game frame as PNG", {}, []),
}


def describe():
    return [{"name": name, "description": desc, "annotations": {"readOnlyHint": name != "propose_text"},
             "inputSchema": {"type": "object", "properties": fields, "required": required, "additionalProperties": False}}
            for name, (_, _, desc, fields, required) in TOOLS.items()]


def call(connection, name, args):
    method, route, _, fields, required = TOOLS[name]
    if not isinstance(args, dict) or set(args) - fields.keys() or not all(k in args for k in required):
        raise ValueError("Invalid tool arguments")
    for field, value in args.items():
        spec = fields[field]
        if spec["type"] == "integer":
            if type(value) is not int or not spec["minimum"] <= value <= spec.get("maximum", 100_000):
                raise ValueError(f"Invalid argument: {field}")
        elif not isinstance(value, str) or len(value) > spec.get("maxLength", 4000):
            raise ValueError(f"Invalid argument: {field}")
    request = "/api/agent/" + route
    data = None
    if method == "GET":
        args = dict(args)
        if name in {"search_texts", "trainers"}:
            args.setdefault("n", 25)
        request += "?" + urlencode(args)
    else:
        data = json.dumps(args).encode()
    access = json.loads(connection.read_text(encoding="utf-8"))
    port = access["port"]
    if type(port) is not int or not 1 <= port <= 65535:
        raise ValueError("Invalid Studio port")
    server = http.client.HTTPConnection("127.0.0.1", port, timeout=60)
    try:
        server.request(method, request, body=data, headers={
            "X-Glyphwerk-Agent": access["key"], "Content-Type": "application/json",
        })
        reply = server.getresponse()
        raw = reply.read(MAX_MESSAGE + 1)
        if len(raw) > MAX_MESSAGE:
            raise ValueError("Studio response is too large")
        if reply.status >= 400:
            raise ValueError(json.loads(raw).get("error") or f"Studio HTTP {reply.status}")
        if reply.getheader("Content-Type") == "image/png":
            item = {"type": "image", "mimeType": "image/png", "data": base64.b64encode(raw).decode()}
        else:
            item = {"type": "text", "text": raw.decode()}
        return {"content": [item]}
    finally:
        server.close()


def answer(request, connection):
    if not isinstance(request, dict) or request.get("jsonrpc") != "2.0" or not isinstance(request.get("method"), str):
        return {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid request"}}
    if "id" not in request:
        return None
    response = {"jsonrpc": "2.0", "id": request["id"]}
    method, params = request["method"], request.get("params", {})
    if not isinstance(params, dict):
        return {**response, "error": {"code": -32602, "message": "Invalid parameters"}}
    if method == "initialize":
        version = params.get("protocolVersion")
        result = {"protocolVersion": version if isinstance(version, str) and version in VERSIONS else "2025-11-25",
                  "capabilities": {"tools": {}}, "serverInfo": {"name": "glyphwerk-mcp", "version": "0.1.0"}}
    elif method == "ping":
        result = {}
    elif method == "tools/list":
        result = {"tools": describe()}
    elif method == "tools/call":
        try:
            result = call(connection, params["name"], params.get("arguments", {}))
        except (ValueError, KeyError, TypeError, OSError, http.client.HTTPException) as exc:
            message = str(exc) if isinstance(exc, ValueError) else "Studio call unavailable. Start with --agent-api."
            result = {"isError": True, "content": [{"type": "text", "text": message}]}
    else:
        return {**response, "error": {"code": -32601, "message": "Method not found"}}
    return {**response, "result": result}


def main(argv=None):
    parser = argparse.ArgumentParser(prog="glyphwerk-mcp")
    parser.add_argument("--connection", type=Path, default=home() / "desk" / "agent.json")
    args = parser.parse_args(argv)
    while line := sys.stdin.buffer.readline(MAX_MESSAGE + 1):
        if len(line) > MAX_MESSAGE:
            print("MCP request exceeds the supported size.", file=sys.stderr)
            return 1
        try:
            response = answer(json.loads(line), args.connection)
        except (ValueError, UnicodeError):
            response = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}
        if response is not None:
            print(json.dumps(response), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
