"""Synthetic tests for glyphwerk.l10n.width_audit (no game data)."""
from __future__ import annotations

import pytest

from glyphwerk import l10n
from glyphwerk.codec.width import FontWidths
from glyphwerk.profile import GameProfile

PROFILE = GameProfile.from_dict({
    "schema_version": 1, "profile_id": "synthetic", "title": "Synthetic",
    "windows": {
        "msgbox_standard": {"max_line_px": 208, "max_lines": 2},
        "tiny": {"max_line_px": 30, "max_lines": 1},
    },
})

# Every glyph advances 10 px, so a run of N "A" is exactly 10*N px wide.
FONTS = FontWidths({byte: 10 for byte in range(256)}, {"default": 60})


def entry(entry_id: str, target: str, **fields) -> dict:
    return {"id": entry_id, "source": "x", "target": target, **fields}


def catalog(*entries: dict) -> dict:
    return {"schema_version": 1, "source_language": "en", "language": "de", "entries": list(entries)}


def test_reports_lines_wider_than_the_window():
    report = l10n.width_audit(
        catalog(entry("wide", "A" * 21), entry("fits", "A" * 20)),
        PROFILE, window="msgbox_standard", fonts=FONTS, worst=5,
    )

    assert report["ok"] is False
    assert report["targets"] == 2 and report["measured"] == 2
    assert report["overflow_entries"] == 1 and report["overflow_lines"] == 1
    assert report["max_px"] == 210
    assert report["worst"] == [{"id": "wide", "category": "uncategorized", "window": "msgbox_standard",
                                "max_px": 210, "lines": [{"page": 1, "line": 1, "px": 210}]}]
    assert report["by_category"]["uncategorized"] == {
        "entries": 2, "overflow_entries": 1, "overflow_lines": 1, "max_px": 210}


def test_entry_window_overrides_the_default_window():
    report = l10n.width_audit(
        catalog(entry("tiny", "A" * 10, window="tiny"), entry("default", "A" * 10)),
        PROFILE, window="msgbox_standard", fonts=FONTS,
    )

    assert report["overflow_entries"] == 1
    assert [row["id"] for row in report["worst"]] == ["tiny"]
    assert report["worst"][0]["window"] == "tiny"


def test_limit_override_applies_to_every_entry():
    data = catalog(entry("default", "A" * 10))

    flagged = l10n.width_audit(data, PROFILE, window="msgbox_standard", limit_px=50, fonts=FONTS)
    assert flagged["overflow_entries"] == 1 and flagged["max_px"] == 100

    exactly_at_limit = l10n.width_audit(data, PROFILE, window="msgbox_standard", limit_px=100, fonts=FONTS)
    assert exactly_at_limit["ok"] is True and exactly_at_limit["overflow_entries"] == 0


def test_excluded_categories_are_skipped():
    report = l10n.width_audit(
        catalog(entry("binary", "A" * 100, category="rom_text"),
                entry("dialogue", "A" * 10, category="dialogue")),
        PROFILE, window="msgbox_standard", fonts=FONTS, exclude_categories=("rom_text",),
    )

    assert report["targets"] == 1
    assert report["overflow_entries"] == 0
    assert set(report["by_category"]) == {"dialogue"}


def test_display_form_is_measured_instead_of_the_full_target():
    report = l10n.width_audit(
        catalog(entry("full", "A" * 100, display="A" * 5)),
        PROFILE, window="msgbox_standard", fonts=FONTS,
    )

    assert report["ok"] is True
    assert report["max_px"] == 50


def test_unknown_window_is_reported_and_untranslated_entries_are_skipped():
    report = l10n.width_audit(
        catalog(entry("unknown", "A", window="missing"), entry("empty", "")),
        PROFILE, window="msgbox_standard", fonts=FONTS,
    )

    assert report["ok"] is False
    assert report["unknown_windows"] == ["unknown"]
    assert report["targets"] == 1 and report["measured"] == 0


def test_worst_list_is_capped_and_sorted_by_width_then_id():
    report = l10n.width_audit(
        catalog(entry("b", "A" * 30), entry("a", "A" * 40), entry("c", "A" * 35)),
        PROFILE, window="msgbox_standard", fonts=FONTS, worst=2,
    )

    assert [row["id"] for row in report["worst"]] == ["a", "c"]


def test_audit_needs_a_window_or_a_limit():
    with pytest.raises(ValueError, match="window"):
        l10n.width_audit(catalog(entry("x", "A")), PROFILE, fonts=FONTS)


def test_a_page_with_more_lines_than_the_window_is_reported():
    report = l10n.width_audit(
        catalog(entry("three", "A\\nA\\nA")),
        PROFILE, window="msgbox_standard", fonts=FONTS,
    )

    assert report["ok"] is False
    assert report["overfull_page_entries"] == 1
    assert report["overfull_pages"] == [{
        "id": "three", "category": "uncategorized", "window": "msgbox_standard",
        "page": 1, "lines": 3, "source_lines": 1,
    }]


def test_a_page_that_grows_beyond_the_source_is_reported_on_its_page():
    report = l10n.width_audit(
        catalog(entry("second", "A\\pA\\nA\\nA")),
        PROFILE, window="msgbox_standard", fonts=FONTS,
    )

    assert report["overfull_page_entries"] == 1
    assert report["overfull_pages"][0]["page"] == 2
    assert report["overfull_pages"][0]["source_lines"] is None


def test_a_source_page_with_the_same_line_count_is_not_growth():
    report = l10n.width_audit(
        catalog(entry("same", "A\\nA\\nA", source="x\\nx\\nx")),
        PROFILE, window="msgbox_standard", fonts=FONTS,
    )

    assert report["ok"] is True
    assert report["overfull_page_entries"] == 0


def test_a_scrolling_page_is_never_line_growth():
    report = l10n.width_audit(
        catalog(entry("scroll", "A\\lA\\lA")),
        PROFILE, window="msgbox_standard", fonts=FONTS,
    )

    assert report["ok"] is True
    assert report["overfull_page_entries"] == 0


def test_line_limit_needs_a_window_or_an_override():
    three_lines = catalog(entry("three", "A\\nA\\nA"))

    no_window = l10n.width_audit(three_lines, PROFILE, limit_px=100, fonts=FONTS)
    assert no_window["max_lines"] is None and no_window["ok"] is True

    override = l10n.width_audit(three_lines, PROFILE, window="msgbox_standard",
                                max_lines=1, fonts=FONTS)
    assert override["overfull_page_entries"] == 1
    assert override["overfull_pages"][0]["lines"] == 3
