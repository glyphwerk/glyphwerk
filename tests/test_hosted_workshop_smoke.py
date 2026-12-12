"""Exercise the existing workshop chain on one generated atlas (#156)."""
from __future__ import annotations

import hashlib
import http.client
import json
import queue
import shutil
import subprocess
import threading
from contextlib import closing
from http.server import HTTPServer
from pathlib import Path

import pytest

from glyphwerk import atlas
from glyphwerk.atlas.demo import DEMO_ROM_LABEL
from glyphwerk.cli import main
from glyphwerk.profile import load_profile
from glyphwerk.studio import Studio
from glyphwerk.studio.server import Exports, make_handler

ROOT = Path(__file__).resolve().parents[1]


def test_demo_atlas_studio_review_chain(tmp_path, capsys):
    db = tmp_path / "demo.db"
    exports = tmp_path / "exports"
    assert main(["atlas", "demo", str(db), "--texts", "300", "--seed", "1"]) == 0
    capsys.readouterr()
    assert main(["atlas", "query", str(db), "--stats"]) == 0
    assert isinstance(json.loads(capsys.readouterr().out), dict)
    assert main(["atlas", "check", str(db)]) == 0
    assert json.loads(capsys.readouterr().out)["missing_context"] == []

    def snapshot():
        with closing(atlas.connect(db, readonly=True)) as conn:
            return [tuple(row) for row in conn.execute(
                "SELECT key, source, target, status, machine FROM text ORDER BY address")]

    before = snapshot()
    assert len(before) == 300
    translated = {row[0]: (row[1], row[2]) for row in before if row[2]}
    assert 10 < len(translated) < len(before)
    assert any(row[4] for row in before)

    # Real loopback HTTP, with a connection created in the server thread.
    ready = queue.Queue()

    def serve():
        profile = load_profile(ROOT / "profiles" / "firered_bpre.json")
        studio = Studio(db, rom=DEMO_ROM_LABEL, user="smoke", profile=profile)
        try:
            with HTTPServer(("127.0.0.1", 0), make_handler(studio, Exports(exports), "smoke-token")) as server:
                server.timeout = 10
                ready.put(server.server_port)
                for _ in range(4):
                    server.handle_request()
        finally:
            studio.close()

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    port = ready.get(timeout=10)

    def get(path, authenticated=True):
        headers = {"X-Glyphwerk-Token": "smoke-token"} if authenticated else {}
        with closing(http.client.HTTPConnection("127.0.0.1", port, timeout=10)) as conn:
            conn.request("GET", path, headers=headers)
            response = conn.getresponse()
            return response.status, response.read()

    status, page = get("/", False)
    assert status == 200 and b"smoke-token" in page
    assert get("/api/stats", False)[0] == 403
    status, raw = get("/api/stats")
    stats = json.loads(raw)
    assert status == 200 and stats["texts"] == 300
    assert stats["translated"] == len(translated)
    assert stats["ai_marked"] == sum(row[4] for row in before)
    status, raw = get("/api/texts?view=ai")
    cards = json.loads(raw)
    assert status == 200 and cards["total"] == stats["ai_marked"]
    assert cards["cards"] and all(card["machine"] == 1 for card in cards["cards"])
    assert not any(f["code"] == "unknown-window" for card in cards["cards"] for f in card["findings"])
    thread.join(timeout=12)
    assert not thread.is_alive()

    # Export through the existing CLI, never through an operation/ROM build.
    assert main(["studio", "export", str(db), "catalog", "--rom-label", DEMO_ROM_LABEL,
                 "--user", "smoke", "--scope", "translated", "--exports", str(exports)]) == 0
    catalog_path = Path(json.loads(capsys.readouterr().out)["path"])
    cards_path = tmp_path / "cards.json"
    assert main(["l10n", "review-pack", "--catalog", str(catalog_path), "--out", str(cards_path)]) == 0
    capsys.readouterr()
    payload = json.loads(cards_path.read_text(encoding="utf-8"))
    assert payload["catalog_sha256"] == hashlib.sha256(catalog_path.read_bytes()).hexdigest()
    assert payload["language"] == "de" and payload["rom"] is None
    assert payload["entries"] == payload["translated"] == len(translated)
    assert {card["id"]: (card["source"], card["target"]) for card in payload["cards"]} == translated
    assert snapshot() == before  # no review, acceptance or clearing of machine markers

    # Exercise the actual #152 JavaScript and its standalone HTML builder.
    node = shutil.which("node")
    if node is None:
        pytest.fail("The hosted workshop smoke test needs Node.js to exercise the review page")
    subprocess.run([node, "web/review/review.test.mjs"], cwd=ROOT, check=True, timeout=30)
    html_path = tmp_path / "review.html"
    subprocess.run([node, "web/review/build-standalone.mjs", str(cards_path), str(html_path)],
                   cwd=ROOT, check=True, timeout=30)
    html = html_path.read_text(encoding="utf-8")
    marker = "window.__GLYPHWERK_CARDS__="
    embedded = html.split(marker, 1)[1].split(";</script>", 1)[0]
    assert json.loads(embedded) == payload
    assert 'src="review.js"' not in html
