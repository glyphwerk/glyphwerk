import pytest

from glyphwerk import l10n
from glyphwerk.profile import GameProfile

PROFILE = GameProfile.from_dict({"schema_version": 1, "profile_id": "s", "title": "S", "windows": {}})


def catalog(**extra):
    return {"schema_version": 1, "language": "de", "entries": [
        {"id": "move.137", "source": "Glare", "target": "Schlangenblick", "max_bytes": 8, **extra},
    ]}


def test_over_budget_entry_is_an_error_by_default():
    findings = l10n.check_catalog(catalog(), PROFILE)
    assert [(f.code, f.severity) for f in findings] == [("byte-budget", "error")]


def test_relocation_plan_turns_the_budget_error_into_a_warning():
    findings = l10n.check_catalog(catalog(placement="relocate"), PROFILE)
    assert [(f.code, f.severity) for f in findings] == [("relocation", "warning")]
    assert "15 bytes incl. terminator" in findings[0].message
    assert "in-place budget 8" in findings[0].message


def test_relocation_plan_does_not_mask_other_errors():
    findings = l10n.check_catalog(catalog(placement="relocate", target="Schlangenblick€"), PROFILE)
    assert {f.code for f in findings} == {"relocation", "unencodable"}


def test_placement_in_po_comment_and_validation():
    assert "#. planned for relocation: may exceed max bytes" in l10n.export_po(
        catalog(placement="relocate"))
    with pytest.raises(ValueError, match="placement"):
        l10n.validate_catalog(catalog(placement="move"))
