import http.client
import io
import json
import subprocess
import sys
import threading
from http.server import ThreadingHTTPServer
from types import SimpleNamespace
from zipfile import ZipFile

import pytest

from glyphwerk.codec.pcs import encode
from glyphwerk.desk import agent_exchange
from glyphwerk.desk.app import Handler


def fixture():
    raw, _ = encode("Vorher [buffer1].")
    rom = bytes(4) + raw + b"\xff"
    edits = []
    return SimpleNamespace(
        rom=rom, lock=threading.RLock(), profile=None,
        agent_proposals=agent_exchange.Proposals(), need_rom=lambda: None,
        texts=lambda: [{"adr": 4, "ende": 4 + len(raw), "zeiger": [], "n_zeiger": 1}],
        world=lambda: {"ok": False}, edit_text=edits.append,
    ), edits


def test_zip_roundtrip_and_stale_changes():
    studio, edits = fixture()
    with ZipFile(io.BytesIO(agent_exchange.export_zip(studio))) as export:
        manifest = export.read("manifest.json")
        row = json.loads(export.read("texts.jsonl"))
        assert row["address"] == "0000004" and "[#" not in row["text"] and "FD02" in row["raw"]
        assert {"glossary.json", "rules.json", "README.md"} <= set(export.namelist())
    zip_data = io.BytesIO()
    with ZipFile(zip_data, "w") as archive:
        archive.writestr("manifest.json", manifest)
        archive.writestr("proposals.jsonl", json.dumps({
            "address": row["address"], "before_sha256": row["before_sha256"], "text": "Neu [buffer1].",
        }))
    pin, proposals = agent_exchange.import_zip(zip_data.getvalue())
    queue = studio.agent_proposals
    with pytest.raises(ValueError, match="anderen ROM"):
        queue.stage(studio, proposals, "wrong")
    with pytest.raises(ValueError, match="Platzhalter"):
        queue.stage(studio, [{"address": row["address"], "before_sha256": row["before_sha256"], "text": "Neu."}], pin)
    key, = queue.stage(studio, proposals, pin)
    assert edits == [] and "+Neu" in queue.pending[key]["diff"]
    old = studio.rom
    studio.rom = old + b"x"
    with pytest.raises(ValueError, match="gewechselt"):
        queue.decide(studio, key, True)
    studio.rom = old
    queue.decide(studio, key, True)
    assert edits == [{"adr": "0000004", "raw": "Neu [buffer1]."}]


def test_agent_token_disallows_approval_and_mcp_uses_stdio(tmp_path):
    studio, edits = fixture()
    server = ThreadingHTTPServer(("127.0.0.1", 0), type("TestHandler", (Handler,), {
        "studio": studio, "sitzung": "test-ui", "agent_key": "test-agent",
    }))
    worker = threading.Thread(target=server.serve_forever)
    worker.start()
    port = server.server_address[1]
    keyfile = tmp_path / "connection.json"
    keyfile.write_text(json.dumps({"port": port, "key": "test-agent"}))
    try:
        request = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-11-25"}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
             "params": {"name": "read_text", "arguments": {"address": "4"}}},
        ]
        result = subprocess.run(
            [sys.executable, "-m", "glyphwerk.desk.mcp", "--connection", str(keyfile)],
            text=True, input="\n".join(map(json.dumps, request)) + "\n",
            capture_output=True, check=True, timeout=15,
        )
        init, catalog, read = map(json.loads, result.stdout.splitlines())
        assert init["result"]["protocolVersion"] == "2025-11-25"
        assert len(catalog["result"]["tools"]) == 12
        current = json.loads(read["result"]["content"][0]["text"])
        assert current["address"] == "0000004"
        body = {"address": "4", "before_sha256": current["before_sha256"], "text": "Weiter [buffer1]."}
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)

        def post(path, credential, data):
            connection.request("POST", path, json.dumps(data), credential)
            reply = connection.getresponse()
            return reply.status, json.loads(reply.read())

        agent = {"X-Glyphwerk-Agent": "test-agent"}
        ui = {"X-Glyphwerk-Token": "test-ui"}
        status, pending = post("/api/agent/propose", agent, body)
        assert status == 202
        assert edits == []
        decision = {"id": pending["pending"][0], "approve": True}
        assert post("/api/agent/decide", agent, decision)[0] == 403
        assert post("/api/edit", agent, {})[0] == 403
        assert post("/api/agent/decide", ui, decision)[0] == 200
        assert len(edits) == 1
        connection.close()
    finally:
        server.shutdown()
        worker.join(timeout=5)
        server.server_close()
