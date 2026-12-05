import json
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

from glyphwerk import review
from glyphwerk.profile import GameProfile

PROFILE = GameProfile.from_dict({
    "schema_version": 1, "profile_id": "synthetic", "title": "Synthetic",
    "windows": {"msgbox_standard": {"max_line_px": 208, "max_lines": 2}, "tiny": {"max_line_px": 30, "max_lines": 1}},
})
STYLE = review.StyleRules.from_dict({
    "max_sentence_words": 6,
    "avoid": [{"pattern": r"\bEs ist wichtig\b", "hint": "Sag es direkt."}],
    "prefer": [{"from": "Sie", "to": "du"}],
})


def catalog():
    return {"schema_version": 1, "source_language": "en", "language": "de", "entries": [
        {"id": "intro.01", "source": "Hello, {PLAYER}!", "target": "Hallo, {PLAYER}!", "window": "msgbox_standard",
         "review": "ai"},
        {"id": "intro.02", "source": "Bye.", "target": "", "window": "msgbox_standard"},
        {"id": "menu.save", "source": "SAVE", "target": "SPEICHERN JETZT", "window": "tiny"},
    ]}


def test_style_rules_flag_long_sentences_avoid_and_prefer():
    text = "Es ist wichtig, dass Sie jetzt sofort und ohne Zögern weitergehen.\\nGut."
    codes = sorted(f.code for f in review.style_findings("x", text, STYLE))
    assert codes == ["style-avoid", "style-long-sentence", "style-prefer"]
    assert review.style_findings("x", "Geh weiter, {PLAYER}!", STYLE) == []
    assert review.style_findings("x", "Siegel", STYLE) == []  # whole word only
    assert review.plain_text("A{PLAYER}[#FC01]B\\pC") == "A B C"
    with pytest.raises(ValueError):
        review.StyleRules.from_dict({"max_sentence_words": 0})


def test_example_style_file_loads():
    rules = review.StyleRules.load(Path(__file__).resolve().parents[1] / "examples/l10n/style_de.json")
    assert rules.max_sentence_words and rules.avoid and rules.prefer


def test_consensus_approval_clears_ai_flag_and_edits_reset_it(tmp_path):
    out = tmp_path / "out.json"
    first = review.Workshop(catalog(), PROFILE, out, reviewer="ana", consensus=2)
    card = first.save("intro.01", target="Hallo, {PLAYER}!", approve=True, comment="passt")
    assert card["review"] == "ai" and card["reviewed_by"] == ["ana"]
    saved = json.loads(out.read_text(encoding="utf-8"))
    second = review.Workshop(saved, PROFILE, out, reviewer="ben", consensus=2)
    card = second.save("intro.01", approve=True)
    assert "review" not in card and card["reviewed_by"] == ["ana", "ben"]
    assert card["comments"] == [{"by": "ana", "text": "passt"}]
    card = second.save("intro.01", target="Hi, {PLAYER}!\nNa?")
    assert card["target"] == "Hi, {PLAYER}!\\nNa?" and card["translated_by"] == "ben" and "reviewed_by" not in card
    assert second.stats()["summary"]["translated"] == 2


def test_approval_refuses_errors_and_empty_entries(tmp_path):
    shop = review.Workshop(catalog(), PROFILE, tmp_path / "out.json", reviewer="ana")
    with pytest.raises(ValueError, match="check errors"):
        shop.save("menu.save", approve=True)
    with pytest.raises(ValueError, match="nothing to approve"):
        shop.save("intro.02", approve=True)
    with pytest.raises(KeyError):
        shop.save("ghost", approve=True)
    assert any(f["code"] == "line-too-wide" for f in shop.check("menu.save", "SPEICHERN JETZT"))
    assert shop.check("menu.save", "OK") == []


def _start(shop):
    server = ThreadingHTTPServer(("127.0.0.1", 0), review.make_handler(shop, "tok"))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_port}"


def _call(url, body=None, token="tok", host=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method="POST" if body is not None else "GET")
    if token:
        req.add_header("X-Glyphwerk-Token", token)
    if body is not None:
        req.add_header("Content-Type", "application/json")
    if host:
        req.add_header("Host", host)
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, resp.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8")


def test_server_api_token_host_and_page(tmp_path):
    out = tmp_path / "out.json"
    shop = review.Workshop(catalog(), PROFILE, out, reviewer="ana", style=STYLE)
    server, base = _start(shop)
    try:
        status, page = _call(base + "/", token=None)
        assert status == 200 and '"tok"' in page and "http" not in page.split("<script>")[1].split("fetch")[0]
        assert _call(base + "/api/entries", token=None)[0] == 403
        assert _call(base + "/api/entries", host="evil.example")[0] == 403
        assert _call(base + "/api/save", {"id": "intro.01", "approve": True}, token="wrong")[0] == 403
        status, body = _call(base + "/api/entries")
        assert status == 200 and [e["id"] for e in json.loads(body)] == ["intro.01", "intro.02", "menu.save"]
        status, body = _call(base + "/api/check", {"id": "intro.01", "target": "Es ist wichtig, Sie."})
        assert {f["code"] for f in json.loads(body)} >= {"style-avoid", "style-prefer"}
        status, body = _call(base + "/api/save", {"id": "intro.01", "approve": True})
        assert status == 200 and "review" not in json.loads(body)
        assert "review" not in json.loads(out.read_text(encoding="utf-8"))["entries"][0]
        status, body = _call(base + "/api/save", {"id": "menu.save", "approve": True})
        assert status == 400 and "check errors" in body
        assert json.loads(_call(base + "/api/stats")[1])["summary"]["reviewed"] == 2
    finally:
        server.shutdown()
        server.server_close()
