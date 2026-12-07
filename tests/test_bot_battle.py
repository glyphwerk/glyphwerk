"""Tests for the deterministic battle move chooser (``glyphwerk.bot.battle``)."""

from __future__ import annotations

import pytest

from glyphwerk.bot.battle import Move, choose_move, rank_moves, type_multiplier

# A small synthetic chart: only the pairs the tests need.
CHART = {
    ("grass", "water"): 2.0,
    ("grass", "fire"): 0.5,
    ("water", "fire"): 2.0,
    ("fire", "grass"): 2.0,
    ("normal", "ghost"): 0.0,
    ("electric", "ground"): 0.0,
    ("grass", "flying"): 0.5,
    ("normal", "water"): 1.0,
    ("normal", "fire"): 1.0,
    ("normal", "flying"): 1.0,
    ("fire", "water"): 0.5,
    ("water", "flying"): 0.5,
}

TACKLE = Move("Tackle", 35, "physical", "normal")
RAZOR_LEAF = Move("Razor Leaf", 55, "physical", "grass")
FLASH = Move("Flash", 0, "status", "normal")
GROWL = Move("Growl", 0, "status", "normal")
EMBER = Move("Ember", 40, "special", "fire")
WATER_GUN = Move("Water Gun", 40, "special", "water")


def test_type_multiplier_multiplies_dual_types() -> None:
    assert type_multiplier("grass", ("water", "flying"), CHART) == pytest.approx(1.0)
    assert type_multiplier("grass", ("water",), CHART) == pytest.approx(2.0)
    assert type_multiplier("normal", ("ghost",), CHART) == 0.0


def test_missing_chart_entry_is_an_error() -> None:
    with pytest.raises(KeyError):
        type_multiplier("ice", ("water",), CHART)


def test_zero_pp_slots_are_skipped() -> None:
    moves = [FLASH, GROWL, RAZOR_LEAF, TACKLE]
    assert choose_move(moves, [0, 15, 25, 35], attacker_types=("grass",)) == 2
    assert choose_move(moves, [0, 15, 0, 35], attacker_types=("grass",)) == 3
    assert choose_move(moves, [0, 0, 0, 0]) is None


def test_status_moves_are_a_fallback_only() -> None:
    moves = [FLASH, GROWL, TACKLE, RAZOR_LEAF]
    # Slot 0 is a status move; the bot must not pick it while Tackle has PP.
    assert choose_move(moves, [5, 5, 35, 0]) == 2
    # With every damaging move out of PP, the first usable status move wins.
    assert choose_move(moves, [5, 5, 0, 0]) == 0


def test_type_advantage_beats_raw_power() -> None:
    # Razor Leaf 55 * 2.0 (water) = 110 beats Tackle 35 and Ember 40 * 0.5.
    moves = [TACKLE, EMBER, RAZOR_LEAF, FLASH]
    assert choose_move(moves, [35, 25, 25, 20], ("water",), chart=CHART,
                       attacker_types=("grass",)) == 2


def test_super_effective_low_power_beats_neutral_high_power() -> None:
    strong_neutral = Move("Strength", 80, "physical", "normal")
    weak_hit = Move("Water Gun", 45, "special", "water")
    moves = [strong_neutral, weak_hit]
    # 45 * 2.0 = 90 beats 80 on a pure fire defender.
    assert choose_move(moves, [15, 25], ("fire",), chart=CHART) == 1
    # The second type cancels the advantage: 45 * 2.0 * 0.5 = 45 < 80.
    assert choose_move(moves, [15, 25], ("fire", "flying"), chart=CHART) == 0


def test_stab_is_applied() -> None:
    # Without STAB both 55 and 55 tie; with STAB Razor Leaf doubles to 82.5.
    other = Move("Psybeam", 65, "special", "psychic")
    moves = [other, RAZOR_LEAF]
    assert choose_move(moves, [10, 10], attacker_types=("grass",)) == 1
    assert choose_move(moves, [10, 10]) == 0


def test_immunity_is_ranked_but_a_status_move_wins() -> None:
    ghost = ("ghost",)
    moves = [TACKLE, FLASH]
    # Tackle cannot hit a ghost; Flash has PP and is the better last resort.
    assert choose_move(moves, [35, 20], ghost, chart=CHART) == 1
    ranked = rank_moves(moves, [35, 20], ghost, chart=CHART)
    assert ranked[0].multiplier == 0.0
    # Without a status move the immune attack is still confirmed.
    assert choose_move([TACKLE], [35], ghost, chart=CHART) == 0


def test_rank_moves_reports_the_numbers() -> None:
    ranked = rank_moves([TACKLE, RAZOR_LEAF], [35, 25], ("water",),
                        chart=CHART, attacker_types=("grass",))
    best = ranked[0]
    assert (best.slot, best.score, best.multiplier, best.stab) == (1, 165.0, 2.0, 1.5)


def test_invalid_inputs_are_rejected() -> None:
    with pytest.raises(ValueError):
        Move("Bad", 300)
    with pytest.raises(ValueError):
        Move("Bad", 10, "weird")
    with pytest.raises(ValueError):
        choose_move([TACKLE], [1, 2])
