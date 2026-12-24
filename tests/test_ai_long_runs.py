"""Long drafting runs: game brief in the prompt, patience with rate limits, nothing lost on a stop."""
import io
import json
import urllib.error

import pytest

from glyphwerk import ai
from glyphwerk.cli import main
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
