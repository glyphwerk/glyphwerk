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


# --------------------------------------------------------------------------
# Which battle menu is on screen?
#
# Pressing A blindly cannot work: while a message box is open A only advances
# the text, but one A too many on the action menu opens the move menu and the
# next A picks whatever slot happens to be highlighted. Missing frames are the
# usual cause, and one misplaced direction opens the party screen behind the
# battle, which never returns.
#
# A cheap, deterministic probe solves it. The action cursor and the move cursor
# live at fixed addresses (0x02023FF8 and 0x02023FFC in FireRed/CFRU). Tapping
# Down for a few frames changes exactly one of them:
#
#   action cursor changed -> the action menu is up
#   move cursor changed   -> the move menu is up
#   nothing changed       -> a message box is waiting for A
#
# Both menus are 2x2 grids, so Down moves two slots and Up/Left clamp at the
# edge. The probe therefore also does half the navigation for us.

ACTION_CURSOR = 0x02023FF8
MOVE_CURSOR = 0x02023FFC

TEXT = "text"
ACTION = "action"
MOVES = "moves"

SLOT_TOKENS = ("up", "down", "left", "right")


@dataclass(frozen=True)
class Probe:
    """Cursor values around one short Down tap, and which menu that implies."""

    action_before: int
    move_before: int
    action_after: int
    move_after: int

    def __post_init__(self) -> None:
        for value in (self.action_before, self.move_before,
                      self.action_after, self.move_after):
            if not 0 <= value <= 3:
                raise ValueError(f"cursor value {value} outside 0..3")

    @property
    def screen(self) -> str:
        """``ACTION``, ``MOVES`` or ``TEXT`` for the probed frame."""
        if self.action_after != self.action_before:
            return ACTION
        if self.move_after != self.move_before:
            return MOVES
        return TEXT

    @property
    def cursor(self) -> int:
        """Slot the cursor sits on *after* the probe tap."""
        return self.action_after if self.screen == ACTION else self.move_after


def grid_keys(current: int, target: int) -> tuple[str, ...]:
    """Direction tokens that move a 2x2 menu cursor from current to target."""
    if not (0 <= current <= 3 and 0 <= target <= 3):
        raise ValueError("menu slots are 0..3")
    keys: list[str] = []
    if target // 2 != current // 2:
        keys.append("down" if target > current else "up")
    if target % 2 != current % 2:
        keys.append("right" if target % 2 > current % 2 else "left")
    return tuple(keys)


def menu_step_keys(probe: Probe, slot: int = 2) -> tuple[str, ...]:
    """Keys for one step of the battle loop, given what the probe saw.

    ``TEXT``: one B advances the message.
    ``ACTION``: walk the cursor back to "Fight" and open the move menu.
    ``MOVES``: walk to ``slot`` and confirm the move.

    B, not A, for ``TEXT``. ``TEXT`` is the probe's word for "the Down tap moved
    nothing", and that also covers a move menu the probe cannot see: when the
    move cursor is not where ``MOVE_CURSOR`` says (it is a per-build address and
    a translation can move it), the tap clamps and the screen reads as ``TEXT``.
    An A there would *fire the highlighted move* - in a measured Radical Red
    fight that was slot 0 every turn, so a healing round and a status round both
    became the same self-buff while the foe kept chipping. B is safe in both
    cases: a message box advances, and a move menu cancels back to the action
    menu without spending PP. The measured loop went from 35 steps per battle
    round to 4.
    """
    screen = probe.screen
    if screen == TEXT:
        return ("b",)
    if screen == ACTION:
        return grid_keys(probe.cursor, 0) + ("a",)
    return grid_keys(probe.cursor, slot) + ("a",)
