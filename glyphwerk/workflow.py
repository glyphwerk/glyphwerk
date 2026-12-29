"""Working rules as data: when a rule applies, when it does not, and how it is enforced.

Long rule texts loaded once at the start of a session get forgotten; rules that fire at the moment of action
do not. A rule pack is JSON; every rule says

- ``when``: actions (``publish``, ``merge``, ``release``, ``report``, ...), keywords in the request, or a tool
  plus a command pattern;
- ``unless``: the exception in plain words (shown with the rule, so the agent can judge it);
- ``enforce``: ``block`` (a hook refuses the command), ``check`` (``workflow check`` fails on files that break
  ``forbid``/``require`` patterns) or ``remind`` (the rule is put in front of the agent when it matches).

The same pack drives Claude Code hooks (``workflow hook``), CI checks and any other agent runtime (Studio, an
API loop, a local model) through ``select``. Later packs override rules with the same id; ``supersedes`` retires
older ids, so a changed decision never stands next to its old version.
"""
from __future__ import annotations

import json
import re
from importlib import resources
from pathlib import Path

ENFORCE = {"block", "check", "remind"}
DEFAULT_PACK = "glyphwerk-default"


def _load_one(source: str) -> dict:
    if source == DEFAULT_PACK:
        text = resources.files("glyphwerk").joinpath("workflow_rules.json").read_text(encoding="utf-8")
    else:
        text = Path(source).read_text(encoding="utf-8")
    pack = json.loads(text)
    validate_pack(pack, source)
    return pack


def validate_pack(pack: dict, name: str = "pack") -> None:
    if pack.get("schema_version") != 1 or not isinstance(pack.get("rules"), list):
        raise ValueError(f"{name}: needs schema_version 1 and a rules list")
    seen = set()
    for rule in pack["rules"]:
        rid = rule.get("id")
        if not isinstance(rid, str) or not re.fullmatch(r"[a-z0-9][a-z0-9-]{1,63}", rid or ""):
            raise ValueError(f"{name}: invalid rule id {rid!r}")
        if rid in seen:
            raise ValueError(f"{name}: duplicate rule id {rid}")
        seen.add(rid)
        if not isinstance(rule.get("rule"), str) or not rule["rule"].strip():
            raise ValueError(f"{name}:{rid}: rule text missing")
        if rule.get("enforce", "remind") not in ENFORCE:
            raise ValueError(f"{name}:{rid}: enforce must be one of {sorted(ENFORCE)}")
        when = rule.get("when", {})
        for pattern in [when.get("command")] + list(rule.get("check", {}).get("forbid", [])) \
                + list(rule.get("check", {}).get("require", [])):
            if pattern:
                re.compile(pattern)
        if rule.get("enforce") == "block" and not when.get("command"):
            raise ValueError(f"{name}:{rid}: a block rule needs when.command")
        check = rule.get("check", {})
        if rule.get("enforce") == "check" and not (check.get("forbid") or check.get("require")):
            raise ValueError(f"{name}:{rid}: a check rule needs check.forbid or check.require")


def load(sources: list[str] | None = None) -> list[dict]:
    """Merge packs in order; later ids win, ``supersedes`` removes retired ids."""
    merged: dict[str, dict] = {}
    for source in sources or [DEFAULT_PACK]:
        for rule in _load_one(source)["rules"]:
            merged[rule["id"]] = dict(rule, pack=source)
    retired = {old for rule in merged.values() for old in rule.get("supersedes", [])}
    return [rule for rid, rule in merged.items() if rid not in retired]


def matches(rule: dict, *, action: str | None = None, text: str | None = None,
            tool: str | None = None, command: str | None = None) -> bool:
    when = rule.get("when", {})
    if action and action in when.get("actions", []):
        return True
    if text:
        low = text.casefold()
        if any(word.casefold() in low for word in when.get("keywords", [])):
            return True
    if command and when.get("command") and (not when.get("tools") or tool in when["tools"]):
        return re.search(when["command"], command, re.MULTILINE) is not None  # a script has several commands
    return False


def select(rules: list[dict], **context) -> list[dict]:
    return [rule for rule in rules if matches(rule, **context)]


def brief(rules: list[dict]) -> str:
    """Short text block for an agent: one line per rule, with its exception."""
    lines = []
    for rule in rules:
        line = f"- [{rule['id']}] {rule['rule']}"
        if rule.get("unless"):
            line += f" (Exception: {rule['unless']})"
        lines.append(line)
    return "\n".join(lines)


def check_files(rules: list[dict], files: list[str]) -> list[dict]:
    findings = []
    for rule in rules:
        if rule.get("enforce") != "check":
            continue
        spec = rule["check"]
        glob = spec.get("files")
        for name in files:
            if glob and not Path(name).match(glob):
                continue
            text = Path(name).read_text(encoding="utf-8", errors="replace")
            for pattern in spec.get("forbid", []):
                for found in re.finditer(pattern, text, re.MULTILINE):
                    line = text.count("\n", 0, found.start()) + 1
                    findings.append({"rule": rule["id"], "file": name, "line": line,
                                     "match": found.group(0)[:60], "message": rule["rule"]})
            for pattern in spec.get("require", []):
                if not re.search(pattern, text, re.MULTILINE):
                    findings.append({"rule": rule["id"], "file": name, "line": 0, "match": "",
                                     "message": f"missing: {pattern} ({rule['rule']})"})
    return findings


def hook_response(event: dict, rules: list[dict]) -> dict | None:
    """Answer a Claude Code hook event (UserPromptSubmit or PreToolUse). Never grants permissions, only denies or
    adds context; returns None when nothing applies."""
    name = event.get("hook_event_name")
    if name == "UserPromptSubmit":
        hits = [r for r in select(rules, text=event.get("prompt", "")) if r.get("enforce", "remind") != "block"]
        if not hits:
            return None
        return {"hookSpecificOutput": {"hookEventName": name,
                                       "additionalContext": "Rules that apply to this request:\n" + brief(hits)}}
    if name == "PreToolUse":
        tool = event.get("tool_name", "")
        command = (event.get("tool_input") or {}).get("command", "")
        if not command:
            return None
        hits = select(rules, tool=tool, command=command)
        blocked = [r for r in hits if r.get("enforce") == "block"]
        if blocked:
            return {"hookSpecificOutput": {"hookEventName": name, "permissionDecision": "deny",
                                           "permissionDecisionReason": "Blocked by working rules:\n" + brief(blocked)}}
        reminders = [r for r in hits if r.get("enforce", "remind") == "remind"]
        if reminders:
            return {"hookSpecificOutput": {"hookEventName": name,
                                           "additionalContext": "Rules for this command:\n" + brief(reminders)}}
    return None
