import json

import pytest

from glyphwerk import stats
from glyphwerk.cli import main
from glyphwerk.profile import GameProfile

PROFILE = GameProfile.from_dict({
    "schema_version": 1, "profile_id": "synthetic", "title": "Synthetic",
    "windows": {"msgbox_standard": {"max_line_px": 208, "max_lines": 2}, "tiny": {"max_line_px": 30, "max_lines": 1}},
})


def catalog():
    return {"schema_version": 1, "source_language": "en", "language": "de", "entries": [
        {"id": "intro.01", "source": "Hello, {PLAYER}!", "target": "Hallo, {PLAYER}!", "window": "msgbox_standard",
         "translated_by": "ana", "reviewed_by": ["ben"]},
        {"id": "intro.02", "source": "Bye.", "target": "Tschüss.", "window": "msgbox_standard", "review": "ai"},
        {"id": "intro.03", "source": "Wait.", "target": "", "window": "msgbox_standard"},
        {"id": "menu.save", "source": "SAVE", "target": "SPEICHERN JETZT", "window": "tiny", "category": "Menus",
         "translated_by": "ben"},
    ]}


def test_counts_groups_people_and_next_steps():
    result = stats.catalog_stats(catalog(), PROFILE)
    s = result["summary"]
    assert (s["total"], s["translated"], s["reviewed"], s["ai_drafts"], s["untranslated"]) == (4, 3, 2, 1, 1)
    assert s["translated_percent"] == 75.0 and s["reviewed_percent"] == 50.0
    assert s["errors"] >= 1 and result["findings_by_code"]["line-too-wide"] >= 1
    groups = {g["group"]: g for g in result["groups"]}
    assert set(groups) == {"Menus", "msgbox_standard"}
    assert groups["Menus"]["with_errors"] == 1 and groups["msgbox_standard"]["ai_drafts"] == 1
    assert result["people"] == [{"name": "ben", "translated": 1, "reviewed": 1},
                                {"name": "ana", "translated": 1, "reviewed": 0}]
    assert result["next_steps"][0].startswith("Fix 1 entries")
    assert any("Review 1 AI drafts" in step for step in result["next_steps"])


def test_achievements_reflect_progress():
    done = {a["id"]: a for a in stats.catalog_stats(catalog(), PROFILE)["achievements"]}
    assert done["first-string"]["achieved"] and done["half"]["achieved"]
    assert not done["complete"]["achieved"] and done["complete"]["progress"] == 0.75
    assert not done["fits"]["achieved"] and not done["reviewed"]["achieved"]
    assert not done["team"]["achieved"] and done["team"]["progress"] == pytest.approx(2 / 3, abs=1e-4)
    assert done["group:Menus"]["achieved"]

    full = catalog()
    full["entries"][1].pop("review")
    full["entries"][2]["target"] = "Warte."
    full["entries"][3]["target"] = "OK"
    full["entries"][2]["translated_by"] = "cem"
    result = stats.catalog_stats(full, PROFILE)
    ach = {a["id"]: a["achieved"] for a in result["achievements"]}
    assert all(ach[k] for k in ("complete", "reviewed", "zero-errors", "fits", "glossary", "team"))
    assert result["next_steps"] == ["Everything is translated, reviewed and passes the checks"]


def test_delta_against_previous_run():
    first = stats.catalog_stats(catalog(), PROFILE)
    more = catalog()
    more["entries"][2]["target"] = "Warte."
    second = stats.catalog_stats(more, PROFILE, previous=first)
    assert second["delta"]["translated"] == 1 and second["delta"]["ai_drafts"] == 0


def test_bad_people_fields_are_rejected():
    bad = catalog()
    bad["entries"][0]["reviewed_by"] = "ben"
    with pytest.raises(ValueError, match="reviewed_by"):
        stats.catalog_stats(bad, PROFILE)


def test_html_escapes_catalog_values_and_badge_colors():
    evil = catalog()
    evil["entries"][3]["category"] = "<script>alert(1)</script>"
    evil["entries"][0]["translated_by"] = '"><img src=x>'
    page = stats.render_html(stats.catalog_stats(evil, PROFILE), title="T & <b>")
    assert "<script>alert" not in page and "<img src=x>" not in page
    assert "&lt;script&gt;" in page and "T &amp; &lt;b&gt;" in page
    assert page.startswith("<!DOCTYPE html>") and "http" not in page.split("<main>")[0]
    b = stats.badge(stats.catalog_stats(catalog(), PROFILE))
    assert b == {"schemaVersion": 1, "label": "de translated", "message": "75 %", "color": "green"}


def test_cli_stats_writes_json_html_and_badge(tmp_path, capsys):
    cat = tmp_path / "catalog.json"
    prof = tmp_path / "profile.json"
    cat.write_text(json.dumps(catalog()), encoding="utf-8")
    prof.write_text(json.dumps({"schema_version": 1, "profile_id": "synthetic", "title": "Synthetic",
                                "windows": {"msgbox_standard": {"max_line_px": 208, "max_lines": 2},
                                            "tiny": {"max_line_px": 30, "max_lines": 1}}}), encoding="utf-8")
    out, page, badge = tmp_path / "stats.json", tmp_path / "report.html", tmp_path / "badge.json"
    assert main(["l10n", "stats", "--catalog", str(cat), "--profile", str(prof), "--out", str(out),
                 "--html", str(page), "--badge", str(badge)]) == 0
    printed = json.loads(capsys.readouterr().out)
    assert printed["summary"]["translated"] == 3
    assert json.loads(out.read_text(encoding="utf-8"))["summary"] == printed["summary"]
    assert "Achievements" in page.read_text(encoding="utf-8")
    assert json.loads(badge.read_text(encoding="utf-8"))["message"] == "75 %"
    assert main(["l10n", "stats", "--catalog", str(cat), "--profile", str(prof), "--previous", str(out)]) == 0
    assert json.loads(capsys.readouterr().out)["delta"]["translated"] == 0
