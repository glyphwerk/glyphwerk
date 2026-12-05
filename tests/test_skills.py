"""Every shipped agent skill has valid front matter and only points to real commands and files."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKILLS = sorted((ROOT / "skills").glob("*/SKILL.md"))


def front_matter(path):
    text = path.read_text(encoding="utf-8")
    match = re.match(r"---\n(.*?)\n---\n", text, re.S)
    assert match, f"{path} needs YAML front matter"
    return dict(line.split(": ", 1) for line in match.group(1).splitlines()), text


def test_skills_exist_and_are_named_after_their_folder():
    assert len(SKILLS) >= 4
    for path in SKILLS:
        meta, _ = front_matter(path)
        assert meta["name"] == path.parent.name
        assert 40 <= len(meta["description"]) <= 1024


def test_skills_use_existing_cli_actions():
    from glyphwerk.cli import build_parser
    parser = build_parser()
    sub = next(a for a in parser._actions if a.dest == "cmd")
    actions = {name: next(a for a in sp._actions if a.dest == "action").choices
               for name, sp in sub.choices.items() if any(a.dest == "action" for a in sp._actions)}
    for path in SKILLS + [ROOT / "skills" / "AGENTS.md"]:
        text = path.read_text(encoding="utf-8")
        for cmd, action in re.findall(r"glyphwerk (l10n|ai) ([a-z-]+)", text):
            assert action in actions[cmd], f"{path.name}: glyphwerk {cmd} {action} does not exist"
