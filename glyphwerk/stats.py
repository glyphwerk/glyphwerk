"""Progress statistics and achievements for translation teams.

``catalog_stats`` turns a catalog plus the game checks into numbers a team can
act on: coverage per group, AI drafts still waiting for a human, error counts by
rule, contributions per person and a list of achievements with their progress.
``render_html`` writes one self-contained report page (no server, no external
assets) and ``badge`` writes a shields.io endpoint JSON for README badges.

Optional catalog fields used here (all other tools ignore them):

* ``category``: group for the report (falls back to ``window``, then the id prefix)
* ``translated_by``: who wrote the current target (string)
* ``reviewed_by``: who approved it (list of strings)
"""
from __future__ import annotations

import html
import json
from collections import Counter, defaultdict
from pathlib import Path

from glyphwerk.codec.width import FontWidths
from glyphwerk.l10n import check_catalog, validate_catalog
from glyphwerk.profile import GameProfile

STATS_SCHEMA = 1
_RENDER_CODES = {"line-too-wide", "too-many-lines", "byte-budget", "unencodable"}


def group_of(entry: dict) -> str:
    if entry.get("category"):
        return str(entry["category"])
    if entry.get("window"):
        return str(entry["window"])
    return entry["id"].split(".", 1)[0]


def _pct(part: int, whole: int) -> float:
    return round(100 * part / whole, 2) if whole else 0.0


def _people(entry: dict) -> tuple[str | None, list[str]]:
    author = entry.get("translated_by")
    reviewers = entry.get("reviewed_by") or []
    if author is not None and not isinstance(author, str):
        raise ValueError(f"{entry['id']}: translated_by must be a string")
    if not isinstance(reviewers, list) or not all(isinstance(r, str) for r in reviewers):
        raise ValueError(f"{entry['id']}: reviewed_by must be a list of strings")
    return author, reviewers


def catalog_stats(catalog: dict, profile: GameProfile, *, fonts: FontWidths | None = None,
                  glossary: list[dict] | None = None, previous: dict | None = None) -> dict:
    """Numbers, groups, people and achievements for one catalog. ``previous`` adds deltas."""
    validate_catalog(catalog)
    findings = check_catalog(catalog, profile, fonts=fonts, glossary=glossary)
    errors_by_id: dict[str, list] = defaultdict(list)
    for finding in findings:
        if finding.severity == "error":
            errors_by_id[finding.id].append(finding)

    groups: dict[str, Counter] = defaultdict(Counter)
    authors: Counter = Counter()
    reviewers: Counter = Counter()
    totals: Counter = Counter()
    for entry in catalog["entries"]:
        author, approved_by = _people(entry)
        translated = bool(entry.get("target"))
        ai_draft = translated and entry.get("review") == "ai"
        reviewed = translated and not ai_draft
        clean = translated and not errors_by_id.get(entry["id"])
        row = groups[group_of(entry)]
        for name, flag in (("total", True), ("translated", translated), ("ai_drafts", ai_draft),
                           ("reviewed", reviewed), ("clean", clean),
                           ("with_errors", bool(errors_by_id.get(entry["id"])))):
            row[name] += int(flag)
            totals[name] += int(flag)
        if translated and author:
            authors[author] += 1
        for name in approved_by:
            reviewers[name] += 1

    by_code = Counter(f.code for f in findings if f.code != "untranslated")
    errors = sum(1 for f in findings if f.severity == "error")
    total = totals["total"]
    summary = {
        "total": total,
        "translated": totals["translated"],
        "reviewed": totals["reviewed"],
        "ai_drafts": totals["ai_drafts"],
        "untranslated": total - totals["translated"],
        "entries_with_errors": totals["with_errors"],
        "errors": errors,
        "warnings": sum(1 for f in findings if f.severity != "error" and f.code != "untranslated"),
        "translated_percent": _pct(totals["translated"], total),
        "reviewed_percent": _pct(totals["reviewed"], total),
        "clean_percent": _pct(totals["clean"], total),
    }
    group_rows = [
        {"group": name, **{k: row[k] for k in ("total", "translated", "reviewed", "ai_drafts", "with_errors")},
         "translated_percent": _pct(row["translated"], row["total"]),
         "reviewed_percent": _pct(row["reviewed"], row["total"])}
        for name, row in sorted(groups.items())
    ]
    people = sorted(
        ({"name": name, "translated": authors[name], "reviewed": reviewers[name]}
         for name in set(authors) | set(reviewers)),
        key=lambda p: (-(p["translated"] + p["reviewed"]), p["name"]),
    )
    result = {
        "schema_version": STATS_SCHEMA,
        "language": catalog.get("language", ""),
        "profile": profile.profile_id,
        "summary": summary,
        "findings_by_code": dict(sorted(by_code.items())),
        "groups": group_rows,
        "people": people,
    }
    result["achievements"] = achievements(result)
    result["next_steps"] = next_steps(result)
    if previous:
        before = previous.get("summary", {})
        result["delta"] = {k: summary[k] - before[k] for k in ("translated", "reviewed", "errors", "ai_drafts")
                           if isinstance(before.get(k), int)}
    return result


def _achievement(key: str, title: str, done: int, goal: int, detail: str) -> dict:
    goal = max(goal, 1)
    return {"id": key, "title": title, "achieved": done >= goal, "progress": round(min(done / goal, 1.0), 4),
            "detail": detail}


def achievements(stats: dict) -> list[dict]:
    s = stats["summary"]
    total = s["total"]
    render_errors = sum(n for code, n in stats["findings_by_code"].items() if code in _RENDER_CODES)
    out = [
        _achievement("first-string", "First string translated", s["translated"], 1,
                     f"{s['translated']} translated"),
        _achievement("quarter", "A quarter done", s["translated"], -(-total // 4), f"{s['translated_percent']} %"),
        _achievement("half", "Halfway there", s["translated"], -(-total // 2), f"{s['translated_percent']} %"),
        _achievement("complete", "Every string translated", s["translated"], total, f"{s['untranslated']} left"),
        _achievement("reviewed", "100 % reviewed by people", s["reviewed"], total,
                     f"{s['ai_drafts']} AI drafts waiting, {s['untranslated']} untranslated"),
        _achievement("zero-errors", "Zero check errors", int(s["errors"] == 0 and s["translated"] > 0), 1,
                     f"{s['errors']} errors"),
        _achievement("fits", "Everything fits the game", int(render_errors == 0 and s["translated"] > 0), 1,
                     f"{render_errors} width, line, byte or font errors"),
        _achievement("glossary", "Glossary clean", int(stats["findings_by_code"].get("glossary", 0) == 0
                                                       and s["translated"] > 0), 1,
                     f"{stats['findings_by_code'].get('glossary', 0)} glossary errors"),
        _achievement("team", "Team of three", len(stats["people"]), 3, f"{len(stats['people'])} people credited"),
    ]
    for group in stats["groups"]:
        out.append(_achievement(f"group:{group['group']}", f"{group['group']} complete", group["translated"],
                                group["total"], f"{group['translated']}/{group['total']}"))
    return out


def next_steps(stats: dict) -> list[str]:
    s = stats["summary"]
    steps = []
    if s["errors"]:
        steps.append(f"Fix {s['entries_with_errors']} entries with check errors ({s['errors']} errors)")
    if s["ai_drafts"]:
        steps.append(f"Review {s['ai_drafts']} AI drafts")
    if s["untranslated"]:
        open_groups = sorted((g for g in stats["groups"] if g["translated"] < g["total"]),
                             key=lambda g: g["total"] - g["translated"])
        nearest = open_groups[0]
        steps.append(f"Translate {s['untranslated']} more strings; closest group: {nearest['group']} "
                     f"({nearest['total'] - nearest['translated']} left)")
    return steps or ["Everything is translated, reviewed and passes the checks"]


def badge(stats: dict, metric: str = "translated") -> dict:
    """shields.io endpoint JSON, e.g. ``https://img.shields.io/endpoint?url=<raw stats-badge.json>``."""
    value = stats["summary"][f"{metric}_percent"]
    color = "brightgreen" if value >= 100 else "green" if value >= 75 else "yellow" if value >= 40 else "orange"
    label = f"{stats['language']} {metric}".strip()
    return {"schemaVersion": 1, "label": label, "message": f"{value:g} %", "color": color}


_CSS = """
:root{--bg:#fbfaf7;--ink:#1d1b18;--mute:#6b665e;--line:#e4e0d8;--accent:#0f6b4f;--warn:#b3541e;--soft:#e7f2ed}
@media (prefers-color-scheme:dark){:root{--bg:#141412;--ink:#f0ede6;--mute:#a39e94;--line:#2e2c28;
--accent:#5cc79c;--warn:#f08a4b;--soft:#1d2d26}}
body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.5 system-ui,sans-serif}
main{max-width:1100px;margin:0 auto;padding:2rem max(5vw,16px)}
h1{font-size:2.2rem;line-height:1.1;margin:0 0 .3rem;letter-spacing:-.02em}
h2{font-size:1.25rem;margin:2.2rem 0 .8rem}
.sub{color:var(--mute);margin:0 0 1.5rem}
.figs{display:grid;grid-template-columns:repeat(auto-fit,minmax(10em,1fr));gap:1rem}
.fig{border-top:3px solid var(--accent);padding-top:.5rem}.fig b{display:block;font-size:2rem;line-height:1.1}
.fig span{color:var(--mute);font-size:.9rem}
.bar{height:10px;background:var(--line);border-radius:5px;overflow:hidden;min-width:6em}
.bar i{display:block;height:100%;background:var(--accent)}
.wrap{overflow-x:auto}table{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums}
th,td{text-align:left;padding:.45rem .6rem;border-bottom:1px solid var(--line);white-space:nowrap}
th{font-size:.85rem;color:var(--mute);font-weight:600}td.num{text-align:right}
.ach{display:grid;grid-template-columns:repeat(auto-fill,minmax(15em,1fr));gap:.8rem}
.badge{border:1px solid var(--line);border-radius:10px;padding:.7rem .8rem;min-width:0}
.badge.on{background:var(--soft);border-color:var(--accent)}.badge b{display:block}
.badge small{color:var(--mute)}ul{padding-left:1.2rem}.warn{color:var(--warn)}
"""


def render_html(stats: dict, *, title: str = "Translation progress") -> str:
    """One static page. Every value from the catalog is escaped."""
    e = html.escape
    s = stats["summary"]
    delta = stats.get("delta", {})

    def fig(value: str, label: str, key: str | None = None) -> str:
        change = ""
        if key in delta and delta[key]:
            change = f" ({delta[key]:+d})"
        return f'<div class="fig"><b>{e(value)}</b><span>{e(label + change)}</span></div>'

    def bar(percent: float) -> str:
        return f'<div class="bar" title="{percent:g} %"><i style="width:{min(percent, 100):g}%"></i></div>'

    rows = "".join(
        f"<tr><td>{e(g['group'])}</td><td class=num>{g['translated']}/{g['total']}</td><td>{bar(g['translated_percent'])}"
        f"</td><td class=num>{g['reviewed_percent']:g} %</td><td class=num>{g['ai_drafts']}</td>"
        f"<td class=num>{g['with_errors']}</td></tr>" for g in stats["groups"])
    badges = "".join(
        f'<div class="badge{" on" if a["achieved"] else ""}"><b>{"✓ " if a["achieved"] else ""}{e(a["title"])}</b>'
        f'{bar(100 * a["progress"])}<small>{e(a["detail"])}</small></div>' for a in stats["achievements"])
    people = "".join(f"<tr><td>{e(p['name'])}</td><td class=num>{p['translated']}</td><td class=num>{p['reviewed']}"
                     f"</td></tr>" for p in stats["people"])
    codes = "".join(f"<li><code>{e(code)}</code>: {n}</li>" for code, n in stats["findings_by_code"].items())
    steps = "".join(f"<li>{e(step)}</li>" for step in stats["next_steps"])
    return "\n".join([
        "<!DOCTYPE html>", '<html lang="en"><head><meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width,initial-scale=1">',
        f"<title>{e(title)}</title><style>{_CSS}</style></head><body><main>",
        f"<h1>{e(title)}</h1>",
        f'<p class="sub">Language {e(stats["language"] or "?")} · profile {e(stats["profile"])} · '
        f'generated by Glyphwerk</p>',
        '<div class="figs">',
        fig(f"{s['translated_percent']:g} %", f"translated ({s['translated']}/{s['total']})", "translated"),
        fig(f"{s['reviewed_percent']:g} %", "reviewed by people", "reviewed"),
        fig(str(s["ai_drafts"]), "AI drafts to review", "ai_drafts"),
        fig(str(s["errors"]), "check errors", "errors"),
        "</div>",
        "<h2>Next steps</h2>", f"<ul>{steps}</ul>",
        "<h2>Achievements</h2>", f'<div class="ach">{badges}</div>',
        "<h2>Groups</h2>",
        '<div class="wrap"><table><thead><tr><th>Group</th><th>Translated</th><th></th><th>Reviewed</th>'
        f"<th>AI drafts</th><th>With errors</th></tr></thead><tbody>{rows}</tbody></table></div>",
        "<h2>People</h2>",
        ('<div class="wrap"><table><thead><tr><th>Name</th><th>Translated</th><th>Reviewed</th></tr></thead>'
         f"<tbody>{people}</tbody></table></div>") if people else
        '<p class="sub">No names yet. Add <code>translated_by</code> and <code>reviewed_by</code> to catalog '
        "entries to credit people here.</p>",
        "<h2>Findings by rule</h2>", f'<ul class="warn">{codes}</ul>' if codes else "<p>None.</p>",
        "</main></body></html>", ""])


def write_outputs(stats: dict, *, html_path: str | None = None, badge_path: str | None = None,
                  title: str = "Translation progress") -> None:
    if html_path:
        Path(html_path).write_text(render_html(stats, title=title), encoding="utf-8", newline="\n")
    if badge_path:
        Path(badge_path).write_text(json.dumps(badge(stats)) + "\n", encoding="utf-8", newline="\n")
