"""Synthetic demo atlas for the hosted workshop, its tests and load tests.

Every string is invented here from a few word lists: no ROM, no game text, no real
offsets. The ROM row is registered from a short byte string, so it has a hash like a
real ROM but nothing to extract. Rows go through ``import_jsonl``, the same path a
project adapter uses, so the demo is checked against the schema like real data.

The result is deterministic for a given ``seed`` and size: the same texts, contexts,
suggestions and votes, in the same order. Only the evidence timestamps differ.
"""
from __future__ import annotations

import json
import random
from pathlib import Path

from glyphwerk.atlas.core import import_jsonl, import_rom, init

__all__ = ["DEMO_ROM_LABEL", "build_demo_atlas", "demo_rows"]

DEMO_ROM_LABEL = "DEMO 1.0"
_BASE_ADDRESS = 0x100000

# (English, German) pairs that combine into short lines. Invented for this demo.
_GREETINGS = [("Hello", "Hallo"), ("Good morning", "Guten Morgen"), ("Hey", "He"), ("Welcome", "Willkommen")]
_THINGS = [("lantern", "Laterne", "die"), ("ferry", "Fähre", "die"), ("old map", "alte Karte", "die"),
           ("bridge", "Brücke", "die"), ("market", "Markt", "der"), ("lighthouse", "Leuchtturm", "der"),
           ("garden", "Garten", "der"), ("workshop", "Werkstatt", "die")]
_PLACES = [("Harbor Town", "Hafenstadt"), ("Mossy Hollow", "Moosgrund"), ("Cinder Pass", "Aschenpass"),
           ("Willow Bay", "Weidenbucht")]
_STATES = [("closed today", "heute geschlossen"), ("open again", "wieder offen"),
           ("full of travelers", "voller Reisender"), ("quiet at night", "nachts still")]
_SPEAKERS = [("Mira", "female"), ("Tobin", "male"), ("Lighthouse keeper", "unknown"), ("Ferry captain", "unknown"),
             ("Ada", "female"), ("Old fisher", "unknown"), ("Rook", "male")]
_TONES = ["friendly", "casual", "formal", "excited", "mysterious", "nervous", "sad", "proud", "neutral"]
_MENU = [("Save", "Sichern"), ("Options", "Optionen"), ("Back", "Zurück"), ("Bag", "Beutel"),
         ("Continue", "Weiter"), ("Quit", "Beenden")]
_HANDLES = ["lena", "jonas", "pia", "emre", "sofia", "tom", "noor", "kai"]
_REVIEWERS = {"pia", "noor"}


def _line(rng: random.Random, kind: str) -> tuple[str, str]:
    if kind == "menu":
        return rng.choice(_MENU)
    g_en, g_de = rng.choice(_GREETINGS)
    t_en, t_de, art = rng.choice(_THINGS)
    p_en, p_de = rng.choice(_PLACES)
    s_en, s_de = rng.choice(_STATES)
    if kind == "sign":
        return f"{p_en}\\nThe {t_en} is {s_en}.", f"{p_de}\\n{art.capitalize()} {t_de} ist {s_de}."
    return (f"{g_en}! The {t_en} in {p_en}\\nis {s_en}.",
            f"{g_de}! {art.capitalize()} {t_de} in {p_de}\\nist {s_de}.")


def _stamp(minute: int) -> str:
    return f"2026-01-01T{minute // 60 % 24:02d}:{minute % 60:02d}:00Z"


def demo_rows(*, texts: int = 300, seed: int = 1, rom: str = DEMO_ROM_LABEL) -> list[dict]:
    """Rows for ``text``, ``context`` and ``suggestion`` (votes need suggestion ids, see ``build_demo_atlas``).

    Status mix: about 20 % untranslated, 40 % translated (half of them AI drafts),
    25 % reviewed, 15 % final. Every reviewed or final spoken line has speaker,
    gender and tone (atlas rule 7); some translated spoken lines have none, which is
    the "context missing" case a workshop has to show.
    """
    if texts < 1:
        raise ValueError("texts must be at least 1")
    rng = random.Random(seed)
    rows: list[dict] = []
    for index in range(texts):
        address = f"0x{_BASE_ADDRESS + index * 0x40:X}"
        kind = rng.choices(["person", "sign", "menu"], weights=[70, 15, 15])[0]
        source, german = _line(rng, kind)
        roll = rng.random()
        status = ("untranslated" if roll < 0.20 else "translated" if roll < 0.60
                  else "reviewed" if roll < 0.85 else "final")
        machine = int(status == "translated" and rng.random() < 0.5)
        text = {"table": "text", "rom": rom, "address": address, "key": f"demo.{index:05d}", "source": source,
                "status": status, "machine": machine, "origin": "ai" if machine else "demo",
                "category": {"person": "dialogue", "sign": "sign", "menu": "menu"}[kind],
                "window_name": "menu_compact" if kind == "menu" else "msgbox_standard",
                "byte_length": len(source) + 1, "max_bytes": len(source) + 1}
        if status != "untranslated":
            text["target"] = german
        rows.append(text)

        context = {"table": "context", "rom": rom, "text_address": address, "origin": "manual",
                   "event": kind, "place": rng.choice(_PLACES)[0]}
        if kind == "person":
            speaker, gender = rng.choice(_SPEAKERS)
            complete = status in ("reviewed", "final") or rng.random() < 0.7
            if complete:
                context.update(speaker=speaker, speaker_gender=gender, tone=rng.choice(_TONES),
                               addresses_player=int(rng.random() < 0.4))
        else:
            context.update(speaker_gender="neutral", tone="neutral", addresses_player=0)
        rows.append(context)

        if status in ("untranslated", "translated") and rng.random() < 0.35:
            for number in range(rng.randint(1, 3)):
                ai = number == 0 and rng.random() < 0.4
                rows.append({"table": "suggestion", "rom": rom, "text_address": address,
                             "target": german if number == 0 else german.replace("!", ".", 1),
                             "author": "ai:demo" if ai else rng.choice(_HANDLES), "machine": int(ai),
                             "created_at": _stamp(index + number)})
    return rows


def _vote_rows(suggestion_ids: list[int], seed: int) -> list[dict]:
    rng = random.Random(seed * 7919 + 17)
    votes: list[dict] = []
    for position, sid in enumerate(suggestion_ids):
        if rng.random() < 0.3:
            continue
        for voter in rng.sample(_HANDLES, rng.randint(1, 4)):
            votes.append({"table": "vote", "suggestion": sid, "voter": voter,
                          "value": 1 if rng.random() < 0.8 else -1,
                          "weight": 2 if voter in _REVIEWERS else 1, "created_at": _stamp(position)})
    return votes


def build_demo_atlas(path: str | Path, *, project: str = "demo-quest-de", texts: int = 300, seed: int = 1,
                     target_language: str = "de") -> dict:
    """Create a new atlas with one synthetic project; returns the import counts.

    Refuses an existing file, like ``atlas init``.
    """
    conn = init(path, project=project, name=f"Demo quest ({target_language})", target_language=target_language,
                player_gender_choice=True)
    try:
        import_rom(conn, project, f"glyphwerk demo rom {project} {seed}".encode(), label=DEMO_ROM_LABEL,
                   role="base", source_name="demo")
        counts = import_jsonl(conn, project, (json.dumps(row, ensure_ascii=False) for row in
                                              demo_rows(texts=texts, seed=seed)), source_name="demo rows")
        ids = [row[0] for row in conn.execute(
            "SELECT s.id FROM suggestion s JOIN text t ON t.id = s.text_id ORDER BY t.address, s.id")]
        counts.update(import_jsonl(conn, project, (json.dumps(row) for row in _vote_rows(ids, seed)),
                                   source_name="demo votes"))
    finally:
        conn.close()
    return counts
