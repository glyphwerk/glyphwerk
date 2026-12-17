"""Working rules as data: loading, layering, selection, file checks and hook answers."""

import io
import json

import pytest

from glyphwerk import workflow
from glyphwerk.cli import main


def test_default_pack_loads_and_is_valid():
    rules = workflow.load()
    ids = {r["id"] for r in rules}
    assert {"never-delete", "verify-as-rendered", "public-text-clean"} <= ids


def test_layered_pack_overrides_and_supersedes(tmp_path):
    pack = tmp_path / "project.json"
    pack.write_text(json.dumps({"schema_version": 1, "rules": [
        {"id": "verify-as-rendered", "rule": "Project wording.", "when": {"keywords": ["patch page"]}},
        {"id": "no-english-savefix", "rule": "The save fix ships only inside the translation.",
         "supersedes": ["image-proof"], "when": {"keywords": ["savefix"]}}]}), encoding="utf-8")
    rules = {r["id"]: r for r in workflow.load(["glyphwerk-default", str(pack)])}
    assert rules["verify-as-rendered"]["rule"] == "Project wording."
    assert "image-proof" not in rules and "no-english-savefix" in rules


def test_select_by_action_keyword_and_command():
    rules = workflow.load()
    assert "owner-only-for-money-and-humans" in {r["id"] for r in workflow.select(rules, action="merge")}
    assert "crash-against-original" in {r["id"] for r in workflow.select(rules, text="Der Bot meldet einen Absturz")}
    hits = workflow.select(rules, tool="Bash", command="cd x && rm -rf build")
    assert [r["id"] for r in hits] == ["never-delete"]
    assert not workflow.select(rules, tool="Bash", command="git rm --cached file")


def test_check_files_finds_dash_and_local_path(tmp_path):
    bad = tmp_path / "post.md"
    bad.write_text("Fertig \u2014 endlich.\nSiehe C:\\Users\\someone\\file\n", encoding="utf-8")
    good = tmp_path / "ok.md"
    good.write_text("Fertig, endlich.\n", encoding="utf-8")
    rules = workflow.select(workflow.load(), action="publish")
    findings = workflow.check_files(rules, [str(bad), str(good)])
    assert {(f["rule"], f["line"]) for f in findings} == {("public-text-clean", 1), ("public-text-clean", 2)}


def test_hook_denies_block_rules_and_never_allows():
    rules = workflow.load()
    deny = workflow.hook_response({"hook_event_name": "PreToolUse", "tool_name": "Bash",
                                   "tool_input": {"command": "sed -i s/a/b/ file.txt"}}, rules)
    assert deny["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert "no-sed-in-place" in deny["hookSpecificOutput"]["permissionDecisionReason"]
    quiet = workflow.hook_response({"hook_event_name": "PreToolUse", "tool_name": "Bash",
                                    "tool_input": {"command": "ls -la"}}, rules)
    assert quiet is None
    remind = workflow.hook_response({"hook_event_name": "PreToolUse", "tool_name": "Bash",
                                     "tool_input": {"command": "gh pr merge 12 --squash"}}, rules)
    assert "permissionDecision" not in remind["hookSpecificOutput"]


def test_hook_adds_context_to_prompts():
    answer = workflow.hook_response({"hook_event_name": "UserPromptSubmit",
                                     "prompt": "Ist die Option auf der Patch-Seite sichtbar?"}, workflow.load())
    assert "verify-as-rendered" in answer["hookSpecificOutput"]["additionalContext"]


def test_invalid_pack_is_refused(tmp_path):
    pack = tmp_path / "bad.json"
    pack.write_text(json.dumps({"schema_version": 1, "rules": [
        {"id": "x-block", "rule": "Blocks nothing.", "enforce": "block", "when": {}}]}), encoding="utf-8")
    with pytest.raises(ValueError):
        workflow.load([str(pack)])


def test_cli_rules_check_and_hook(tmp_path, capsys, monkeypatch):
    assert main(["workflow", "rules", "--for", "release"]) == 0
    assert "accept-against-last-release" in capsys.readouterr().out
    post = tmp_path / "news.md"
    post.write_text("Neu \u2013 jetzt.\n", encoding="utf-8")
    assert main(["workflow", "check", "--for", "publish", "--files", str(post)]) == 1
    assert json.loads(capsys.readouterr().out)["findings"][0]["rule"] == "public-text-clean"
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(
        {"hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_input": {"command": "rm -rf out"}})))
    assert main(["workflow", "hook"]) == 0
    assert json.loads(capsys.readouterr().out)["hookSpecificOutput"]["permissionDecision"] == "deny"
