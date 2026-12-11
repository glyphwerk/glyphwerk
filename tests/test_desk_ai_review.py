import json

import pytest

from glyphwerk.codec.pcs import encode
from glyphwerk.desk.ai_review import ReviewError, Reviews


def test_approval_is_explicit_and_retains_control_codes(tmp_path):
    review = Reviews()
    before = "[buffer1] wartet."
    raw, _ = encode(before)
    rom = bytes(4) + raw
    proposal = review.draft("12345678", 4, before, raw, {
        "suggestion": "[buffer1] wartet hier.", "reason": "Klarer", "creative": True,
    })
    assert not list(tmp_path.iterdir())
    with pytest.raises(ReviewError, match="selbst entscheiden"):
        review.decide(tmp_path, proposal["id"], "12345678", rom, proposal["suggestion"], False, True)
    with pytest.raises(ReviewError, match="Steuercodes"):
        review.decide(tmp_path, proposal["id"], "12345678", rom, "Wartet hier.", True, True)
    result = review.decide(tmp_path, proposal["id"], "12345678", rom, proposal["suggestion"], True, True)
    record = json.loads((tmp_path / result["file"]).read_text(encoding="utf-8"))
    assert record["before_hex"] == raw.hex()
    assert record["approved_text"] == proposal["suggestion"]
    with pytest.raises(ReviewError, match="bereits bearbeitet"):
        review.decide(tmp_path, proposal["id"], "12345678", rom, proposal["suggestion"], True, True)


def test_wrong_rom_and_rejection_do_not_write(tmp_path):
    review = Reviews()
    raw, _ = encode("Vorher")
    item = review.draft("12345678", 0, "Vorher", raw, {
        "suggestion": "Nachher", "reason": "", "creative": False,
    })
    with pytest.raises(ReviewError, match="aktuellen ROM"):
        review.decide(tmp_path, item["id"], "87654321", raw, "Nachher", False, True)
    assert review.decide(tmp_path, item["id"], "12345678", raw, "", False, False) == {"status": "rejected"}
    assert not list(tmp_path.iterdir())
