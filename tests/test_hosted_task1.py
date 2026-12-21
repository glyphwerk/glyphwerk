"""Hosted workshop task 1: smoke test the existing synthetic workflow.

No game text, ROM files, patches, external services or project credentials.
Generated databases, packages and cards exist only inside pytest tmp_path.
"""
from __future__ import annotations

import hashlib
import json
import shutil
import socket
import subprocess
import sys
import time
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from urllib.error import URLError
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]
DEMO_ROM = "DEMO 1.0"


def _cli(*args: str) -> str:
    """Run the CLI module with the active Python interpreter."""
    result = subprocess.run(
        [sys.executable, "-m", "glyphwerk", *args], cwd=ROOT, capture_output=True, text=True,
        check=False, timeout=60,
    )
    assert result.returncode == 0, (
        f"glyphwerk {' '.join(args)} failed ({result.returncode}):\n"
        f"{result.stdout}\n{result.stderr}"
    )
    return result.stdout


def _free_local_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


class _QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, _format: str, *_args: object) -> None:
        pass


def test_synthetic_atlas_studio_and_review_page_round_trip(tmp_path: Path) -> None:
    db = tmp_path / "demo.db"
    exports = tmp_path / "exports"
    website = tmp_path / "site"
    website.mkdir()

    message = _cli("atlas", "demo", str(db), "--texts", "300", "--seed", "1")
    assert "synthetic, no game text" in message
    stats = json.loads(_cli("atlas", "query", str(db), "--stats"))
    assert stats["rows"]["text"] == 300
    assert stats["rows"]["context"] == 300
    assert stats["rows"]["suggestion"] > 0
    assert stats["rows"]["vote"] > 0
    assert stats["roms"][0]["texts"] == 300
    assert stats["roms"][0]["ai_marked"] > 0

    checked = json.loads(_cli("atlas", "check", str(db)))
    assert not checked["missing_context"]
    assert not checked["pronoun_lock"]

    # Actually open Studio's HTTP service on a temporary loopback port.
    port = _free_local_port()
    process = subprocess.Popen(
        [sys.executable, "-m", "glyphwerk", "studio", "open", str(db), "--rom-label", DEMO_ROM,
         "--user", "demo-reviewer", "--port", str(port)],
        cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )
    try:
        for _ in range(60):
            if process.poll() is not None:
                break
            try:
                with urlopen(f"http://127.0.0.1:{port}/", timeout=1) as response:
                    page = response.read().decode("utf-8")
                    assert response.status == 200
                    assert "<html" in page.lower()
                    break
            except (OSError, URLError):
                time.sleep(0.1)
        else:
            raise AssertionError("Studio did not serve its local HTML page")
        assert process.poll() is None, "Studio process exited unexpectedly"
    finally:
        process.terminate()
        try:
            stdout, stderr = process.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            stdout, stderr = process.communicate(timeout=5)
    assert "page" in locals(), f"Studio failed to open: {stdout}\n{stderr}"

    result = json.loads(_cli(
        "studio", "export", str(db), "catalog", "--rom-label", DEMO_ROM,
        "--user", "demo-reviewer", "--scope", "translated", "--exports", str(exports),
    ))
    catalog_path = Path(result["path"])
    catalog = json.loads(catalog_path.read_text(encoding="utf-8"))
    assert catalog["language"] == "de"
    assert catalog["entries"]
    assert len(catalog["entries"]) == result["entries"]
    assert all(entry["id"].startswith("demo.") for entry in catalog["entries"])

    cards_path = website / "cards.json"
    pack_result = json.loads(_cli(
        "l10n", "review-pack", "--catalog", str(catalog_path),
        "--out", str(cards_path), "--limit", "10",
    ))
    assert pack_result["cards"] == 10
    payload = json.loads(cards_path.read_text(encoding="utf-8"))
    assert payload["catalog_sha256"] == hashlib.sha256(catalog_path.read_bytes()).hexdigest()
    assert payload["entries"] == result["entries"]
    assert payload["translated"] == result["entries"]
    assert payload["language"] == "de"
    assert len(payload["cards"]) == 10
    assert all(card["id"].startswith("demo.") for card in payload["cards"])
    assert all(card["source"] and card["target"] for card in payload["cards"])

    # The static review page loads these generated cards over loopback HTTP.
    for name in ("index.html", "review.js"):
        shutil.copy2(ROOT / "web" / "review" / name, website / name)
    handler = partial(_QuietHandler, directory=str(website))
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        url = f"http://127.0.0.1:{server.server_port}"
        with urlopen(url + "/cards.json", timeout=5) as response:
            served = json.loads(response.read())
        assert served["catalog_sha256"] == payload["catalog_sha256"]
        assert len(served["cards"]) == 10
        with urlopen(url + "/index.html", timeout=5) as response:
            html = response.read().decode("utf-8")
        assert "data-workshop" in html
        assert 'src="review.js"' in html
        with urlopen(url + "/review.js", timeout=5) as response:
            assert b"readCards" in response.read()
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)

    # Interactive card logic and JSON verdict export are covered separately by
    # web/review/review.test.mjs and tests/test_review_cards.py.
