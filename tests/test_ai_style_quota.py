"""Quota-headroom routing and house style in AI drafts (issue #52)."""
import json
import sys

from glyphwerk import ai
from glyphwerk.profile import GameProfile
from glyphwerk.review import StyleRules

PROFILE = GameProfile.from_dict({"schema_version": 1, "profile_id": "s", "title": "S",
                                 "windows": {"msgbox_standard": {"max_line_px": 208, "max_lines": 2}}})

# First call answers "He, ..." (style hint), the redraft answers "Hey, ...". Counts calls in a file.
STYLED = '''
import json, sys, pathlib
sys.stdin.reconfigure(encoding="utf-8")
sys.stdout.reconfigure(encoding="utf-8")
text = sys.stdin.read()
log = pathlib.Path(sys.argv[1])
calls = int(log.read_text()) if log.exists() else 0
log.write_text(str(calls + 1))
pathlib.Path(sys.argv[1] + f".{calls}.txt").write_text(text, encoding="utf-8")
items = json.loads(text[text.index("\\n\\n[") + 2:])
word = "He" if calls == 0 or log.with_suffix(".he").exists() else "Hey"
print(json.dumps([{"id": i["id"], "target": word + ", Welt!"} for i in items]))
'''


def catalog(n):
    return {"schema_version": 1, "source_language": "en", "language": "de",
            "entries": [{"id": f"e{i}", "source": f"Hi, world {i}!", "target": "", "window": "msgbox_standard"}
                        for i in range(n)]}


def styled_cli(tmp_path):
    script = tmp_path / "styled.py"
    script.write_text(STYLED, encoding="utf-8")
    log = tmp_path / "calls"
    return {"kind": "cli", "command": [sys.executable, str(script), str(log)], "model": "m"}, log


def test_quota_strategy_prefers_most_headroom(tmp_path):
    quota = tmp_path / "quota.json"
    quota.write_text(json.dumps({"accounts": [
        {"key": "a", "week": {"used": 70.0}, "five": {"used": 10.0}},
        {"key": "b", "week": {"used": 20.0}, "five": {"used": 85.0}},
        {"key": "c", "week": {"used": 30.0}, "five": {"used": 5.0}},
    ]}), encoding="utf-8")
    echo, _ = styled_cli(tmp_path)
    config = {"providers": {"sub-a": {**echo, "quota_account": "a"}, "sub-b": {**echo, "quota_account": "b"},
                            "sub-c": {**echo, "quota_account": "c"}, "api": {**echo}},
              "roles": {"translate": ["api", "sub-a", "sub-b", "sub-c"]}, "routing": {"strategy": "quota"}}
    ai.validate_config(config)
    budget = ai.Budget(quota_file=str(quota), stop_at_week_percent=90, stop_at_five_percent=95)
    router = ai.Router(config, "translate", budget)
    order = sorted(["api", "sub-a", "sub-b", "sub-c"], key=router._quota_key)
    assert order == ["sub-c", "sub-a", "sub-b", "api"]  # c 0.33, a 0.78, b 0.89, api has no quota data
    assert budget.quota_load("a") == 70.0 / 90 and budget.quota_load("missing") is None
    assert ai.Budget().quota_load("a") is None


def test_style_rules_go_into_prompt_and_trigger_one_redraft(tmp_path):
    cli, log = styled_cli(tmp_path)
    config = {"providers": {"sub": cli}, "roles": {"translate": "sub"}}
    style = StyleRules.from_dict({"max_sentence_words": 12,
                                  "avoid": [{"pattern": r"\bHe\b(?=[,!])", "hint": "Hey"}]})
    result = ai.suggest(catalog(2), PROFILE, config, batch_size=2, style=style)
    assert result.accepted == ["e0", "e1"] and result.calls == 2
    assert [e["target"] for e in result.catalog["entries"]] == ["Hey, Welt!", "Hey, Welt!"]
    first = (tmp_path / "calls.0.txt").read_text(encoding="utf-8")
    second = (tmp_path / "calls.1.txt").read_text(encoding="utf-8")
    assert "House style from the review team" in first and "at most 12 words" in first
    assert "style-avoid" in second


def test_style_never_blocks_a_draft(tmp_path):
    cli, log = styled_cli(tmp_path)
    log.with_suffix(".he").write_text("")  # every answer says "He, ..."
    config = {"providers": {"sub": cli}, "roles": {"translate": "sub"}}
    style = StyleRules.from_dict({"avoid": [{"pattern": r"\bHe\b(?=[,!])"}]})
    result = ai.suggest(catalog(1), PROFILE, config, style=style)
    assert result.accepted == ["e0"] and result.calls == 2 and not result.rejected
    assert ai.style_prompt(None) == "" and ai.style_prompt(StyleRules()) == ""
