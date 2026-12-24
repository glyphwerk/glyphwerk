"""Long drafting runs: game brief in the prompt, patience with rate limits, nothing lost on a stop."""
import io
import json
import urllib.error

import pytest

from glyphwerk import ai, flow
from glyphwerk.cli import main
from glyphwerk.codec.width import FontWidths
from glyphwerk.profile import GameProfile

PROFILE = {"schema_version": 1, "profile_id": "s", "title": "S", "windows": {}}


def catalog(n):
    return {"schema_version": 1, "source_language": "en", "language": "de",
            "entries": [{"id": f"e{i}", "source": f"Line {i}", "target": ""} for i in range(n)]}


def config(**spec):
    return {"providers": {"api": {"kind": "openai", "model": "m", "base_url": "https://example.invalid/v1", **spec}},
            "roles": {"translate": "api"}}


def answer(body):
    items = json.loads(body["messages"][1]["content"])
    rows = [{"id": i["id"], "target": "DE " + i["source"]} for i in items]
    return {"choices": [{"message": {"content": json.dumps(rows)}}]}


def test_brief_reaches_every_prompt(monkeypatch):
    seen = []
    monkeypatch.setattr(ai, "_post", lambda url, body, *a: seen.append(body) or answer(body))
    ai.suggest(catalog(4), GameProfile.from_dict(PROFILE), config(), batch_size=2, brief="The player is a girl.\n")
    assert len(seen) == 2 and all("About this game: The player is a girl." in b["messages"][0]["content"] for b in seen)


def test_retries_wait_for_the_service(monkeypatch):
    calls, waits = [], []

    def urlopen(request, timeout):
        calls.append(request)
        if len(calls) < 3:
            headers = {"retry-after": "7"} if len(calls) == 1 else {}
            raise urllib.error.HTTPError("u", 429, "slow down", headers, None)
        return io.BytesIO(json.dumps(answer(json.loads(request.data))).encode())

    monkeypatch.setattr(ai.urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(ai.time, "sleep", waits.append)
    result = ai.suggest(catalog(1), GameProfile.from_dict(PROFILE), config(retries=3))
    assert result.accepted == ["e0"] and waits == [7, 10]


@pytest.mark.parametrize("headers, body", [({"retry-after": "52613"}, b""), ({}, b'{"retryDelay": "52613s"}')])
def test_used_up_daily_limit_hands_over_at_once(monkeypatch, headers, body):
    asked = []

    def urlopen(request, timeout):
        sent = json.loads(request.data)
        asked.append(sent["model"])
        if sent["model"] == "m":
            raise urllib.error.HTTPError("u", 429, "quota", headers, io.BytesIO(body))
        return io.BytesIO(json.dumps(answer(sent)).encode())

    monkeypatch.setattr(ai.urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(ai.time, "sleep", lambda s: pytest.fail("must not wait"))
    chain = config(retries=5)
    chain["providers"]["second"] = {**chain["providers"]["api"], "model": "m2"}
    chain["roles"]["translate"] = ["api", "second"]
    result = ai.suggest(catalog(6), GameProfile.from_dict(PROFILE), {**chain, "routing": {"failure_limit": 5}}, batch_size=2)
    assert len(result.accepted) == 6 and asked == ["m", "m2", "m2", "m2"]


def test_no_retry_on_client_errors(monkeypatch):
    def urlopen(request, timeout):
        raise urllib.error.HTTPError("u", 400, "bad", {}, None)

    monkeypatch.setattr(ai.urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(ai.time, "sleep", lambda s: pytest.fail("must not wait"))
    with pytest.raises(ai.NoProviderAvailable):
        ai.suggest(catalog(1), GameProfile.from_dict(PROFILE), config(retries=3))


def test_stopped_run_keeps_accepted_drafts(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(ai, "_post", lambda url, body, *a: answer(body))
    for name, data in (("c", catalog(6)), ("p", PROFILE), ("g", {**config(), "budget": {"max_calls": 2}})):
        (tmp_path / f"{name}.json").write_text(json.dumps(data), encoding="utf-8")
    out = tmp_path / "out.json"
    rc = main(["ai", "suggest", "--config", str(tmp_path / "g.json"), "--catalog", str(tmp_path / "c.json"),
               "--profile", str(tmp_path / "p.json"), "--batch-size", "2", "--out", str(out)])
    assert rc == 3 and json.loads(capsys.readouterr().err)["saved"] == 4
    targets = [e["target"] for e in json.loads(out.read_text(encoding="utf-8"))["entries"]]
    assert targets == ["DE Line 0", "DE Line 1", "DE Line 2", "DE Line 3", "", ""]


@pytest.mark.parametrize("text, expected", [
    ('[{"id": "a", "target": "Eins\\nzwei\\lDrei"}]', {"a": "Eins\\nzwei\\lDrei"}),
    ('[{"id": "a", "target": "Eins\nzwei\\lDrei\\p.\\."}, {"id": "b", "target": "Gut"}]',
     {"a": "Eins\\nzwei\\lDrei\\p.\\.", "b": "Gut"}),
    ('[{"id": "a", "target": "Er sagte "Ja"."},\n {"id": "b", "target": "Gut\\n!"}]',
     {"a": 'Er sagte "Ja".', "b": "Gut\\n!"}),
    ('```json\n[{"id": "a", "target": "Fertig"}, {"id": "b", "target": "Abgeschn', {"a": "Fertig"}),
    ('[{"id": "a", "target": "Eins\nzwei"}]', {"a": "Eins\\nzwei"}),
])
def test_broken_json_costs_only_the_broken_row(text, expected):
    assert ai.parse_answer(text) == expected


def test_answer_without_rows_is_an_error():
    for text in ("Sorry.", "[nothing here]"):
        with pytest.raises(ValueError):
            ai.parse_answer(text)


def test_flow_round_trip_and_fixed_layouts():
    text = "Hello there, my friend!\\nHow are you\\ltoday?\\pBye."
    assert flow.to_flow(text) == "Hello there, my friend! How are you today? ¶ Bye."
    fonts = FontWidths.load()
    broken = flow.from_flow("Guten Tag, mein Freund! Wie geht es dir denn heute so? ¶ Bis bald.", fonts, 120)
    assert broken.count("\\p") == 1 and "\\n" in broken and "\\l" in broken
    assert flow.to_flow(broken) == "Guten Tag, mein Freund! Wie geht es dir denn heute so? ¶ Bis bald."
    assert flow.to_flow("Your \\pk\\mn are\\nfine.\\pBye.") == "Your \\pk\\mn are fine. ¶ Bye."
    assert flow.is_fixed("Row 1\\nRow 2\\nRow 3") and flow.is_fixed("  Title") and not flow.is_fixed(text)


def test_flow_sends_prose_and_sets_breaks(monkeypatch):
    seen = []

    def post(url, body, *a):
        items = json.loads(body["messages"][1]["content"])
        seen.append(items)
        # the first answer loses the page mark, the second one is right
        good = "Ein ziemlich langer Satz für das schmale Fenster hier. ¶ Ende."
        rows = [{"id": i["id"], "target": good if len(seen) > 1 else good.replace(" ¶", "")} for i in items]
        return {"choices": [{"message": {"content": json.dumps(rows)}}]}

    monkeypatch.setattr(ai, "_post", post)
    data = catalog(1)
    data["entries"][0]["source"] = "A long\\nline.\\pThe end."
    result = ai.suggest(data, GameProfile.from_dict(PROFILE), config(), flow_px=120)
    assert seen[0][0]["source"] == "A long line. ¶ The end." and "previous_attempt_failed" in seen[1][0]
    target = result.catalog["entries"][0]["target"]
    assert "¶" not in target and target.endswith("\\pEnde.") and "\\n" in target


def test_rows_may_echo_the_source_and_one_garbled_answer_is_asked_again(monkeypatch):
    text = '[{"id": "a", "source": "x \\q y", "target": "Eins"}, {"id": "b", "target": "Zwei \\l drei"}]'
    assert ai.parse_answer(text) == {"a": "Eins", "b": "Zwei \\l drei"}
    answers = iter(["Sorry, what?", '[{"id": "e0", "target": "Gut"}]'])
    monkeypatch.setattr(ai, "_post", lambda *a: {"choices": [{"message": {"content": next(answers)}}]})
    assert ai.suggest(catalog(1), GameProfile.from_dict(PROFILE), config()).accepted == ["e0"]


def test_fixed_page_is_broken_again_for_its_window():
    fonts = FontWidths.load()
    source = "A warm hat that boosts\\nthe power of all of the\\nNormal-type moves."
    px, lines = flow.box(source, fonts)
    assert lines == 3 and flow.is_screen(source)
    fitted = flow.refit("Eine warme Mütze, die Normal-Attacken stärker macht.", fonts, px, lines)
    assert fitted.count("\\n") == 2 and "\\l" not in fitted
    assert flow.box(fitted, fonts)[0] <= px
    assert flow.refit("Eine warme Mütze, " * 9, fonts, px, lines) is None
    assert flow.refit("Hallo\\n\\nWelt", fonts, 200, 3) == "Hallo\\n\\nWelt"


@pytest.mark.parametrize("text", ["One\\nTwo", "One\\nTwo\\lThree", "A\\nB\\nC\\pD", "A  1\\nB  2\\nC  3"])
def test_scrolling_and_table_texts_are_no_screens(text):
    assert not flow.is_screen(text)


def test_too_long_screen_is_asked_again_for_shorter_wording(monkeypatch):
    prompts = []

    def post(url, body, *a):
        prompts.append(body["messages"][1]["content"])
        items = json.loads(prompts[-1])
        target = "Viel zu lang für dieses Fenster. " * 6 if len(prompts) == 1 else "Kurz und gut."
        return {"choices": [{"message": {"content": json.dumps([{"id": i["id"], "target": target} for i in items])}}]}

    monkeypatch.setattr(ai, "_post", post)
    kat = catalog(1)
    kat["entries"][0]["source"] = "The first line here\\nand the second one\\nand a third."
    result = ai.suggest(kat, GameProfile.from_dict(PROFILE), config(), flow_px=206)
    assert result.accepted == ["e0"] and "shorter wording" in prompts[1]
    assert result.catalog["entries"][0]["target"] == "Kurz und gut."
