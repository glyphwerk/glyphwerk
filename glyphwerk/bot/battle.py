"""Deterministic battle move choice: power, type advantage and PP.

A blind A press only works while the first move slot holds a damaging move.
The Radical Red starter starts with Tackle in slot 0 but replaces it with
Flash at level 10; from then on every "A" pick is a status move with no PP
and the battle never ends. The bot therefore has to choose a slot on purpose.

This module is pure data and no I/O: the caller reads the four move slots and
their PP from a party dump (``glyphwerk.bot.party``) and supplies a move table
and a type chart from its game profile. Keeping both tables outside the module
means the same chooser works for FireRed, CFRU and pokeemerald profiles.

The heuristic is deliberately simple and explainable:

1. Skip slots with no PP left.
2. Score every damaging move as ``power * type_multiplier * stab``. A move
   that cannot hit a defender type at all (multiplier 0) scores 0 and is only
   used when nothing else is available.
3. Prefer the highest score; on a tie prefer more raw power, then the lower
   slot. The lower-slot tie-break keeps the choice stable from turn to turn.
4. If no damaging move is usable, fall back to the first usable status move,
   so the caller can still confirm something instead of opening the menu
   repeatedly.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass


@dataclass(frozen=True)
class Move:
    """One move as the bot needs it; ``power`` 0 means a status move."""

    name: str
    power: int
    kind: str = "physical"
    type: str | None = None

    def __post_init__(self) -> None:
        if self.power < 0 or self.power > 255:
            raise ValueError(f"move power {self.power} outside 0..255")
        if self.kind not in ("physical", "special", "status"):
            raise ValueError(f"unknown move kind {self.kind!r}")


@dataclass(frozen=True)
class MoveChoice:
    """A ranked slot with the numbers that produced the rank."""

    slot: int
    move: Move
    pp: int
    score: float
    multiplier: float
    stab: float


def type_multiplier(
    move_type: str | None,
    defender_types: tuple[str, ...],
    chart: Mapping[tuple[str, str], float] | None,
) -> float:
    """Product of the chart entries for every defender type.

    A missing chart or move type is neutral (1.0). A missing chart entry is
    an error: silently treating a known immunity as neutral would make the
    chooser recommend a move that cannot hit.
    """
    if chart is None or move_type is None:
        return 1.0
    if not defender_types:
        return 1.0
    result = 1.0
    for defender in defender_types:
        key = (move_type, defender)
        if key not in chart:
            raise KeyError(f"type chart has no entry {key!r}")
        result *= chart[key]
    return result


def rank_moves(
    moves: tuple[Move, ...] | list[Move],
    pp: tuple[int, ...] | list[int],
    defender_types: tuple[str, ...] = (),
    *,
    chart: Mapping[tuple[str, str], float] | None = None,
    attacker_types: tuple[str, ...] = (),
) -> list[MoveChoice]:
    """Return the usable slots, best first; empty when every slot has 0 PP."""
    if len(moves) != len(pp):
        raise ValueError(f"{len(moves)} moves but {len(pp)} PP values")
    ranked: list[MoveChoice] = []
    for slot, (move, left) in enumerate(zip(moves, pp, strict=True)):
        if left <= 0:
            continue
        multiplier = type_multiplier(move.type, defender_types, chart)
        stab = 1.5 if move.type is not None and move.type in attacker_types else 1.0
        if move.power == 0 or move.kind == "status":
            score = 0.0
        else:
            score = move.power * multiplier * stab
        ranked.append(MoveChoice(slot, move, left, score, multiplier, stab))
    ranked.sort(key=lambda choice: (-choice.score, -choice.move.power, choice.slot))
    return ranked


def choose_move(
    moves: tuple[Move, ...] | list[Move],
    pp: tuple[int, ...] | list[int],
    defender_types: tuple[str, ...] = (),
    *,
    chart: Mapping[tuple[str, str], float] | None = None,
    attacker_types: tuple[str, ...] = (),
) -> int | None:
    """Return the best usable slot (0-based) or ``None`` when all PP is gone."""
    ranked = rank_moves(moves, pp, defender_types, chart=chart,
                        attacker_types=attacker_types)
    if not ranked:
        return None
    damaging = [choice for choice in ranked if choice.move.power > 0
                and choice.move.kind != "status" and choice.multiplier > 0]
    if damaging:
        return damaging[0].slot
    # Nothing can hit: a status move is still more useful than spending PP on
    # an immunity, and an immune damaging move is the last resort.
    status = [choice for choice in ranked
              if choice.move.kind == "status" or choice.move.power == 0]
    return status[0].slot if status else ranked[0].slot
