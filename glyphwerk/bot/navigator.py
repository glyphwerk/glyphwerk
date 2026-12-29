"""Profile-driven deterministic action navigator combining journal, quest targets & battle choice (#108).

Integrates ``glyphwerk.bot.battle`` (#108) with profile-driven cursor addresses,
direction-aware 2x2 menu probing (preventing bottom-row clamps on slots 2/3),
safe 0-PP Struggle / double-battle key steps, and optional quest-log priority boosts.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from glyphwerk.bot.battle import Move, choose_move, grid_keys
from glyphwerk.bot.bot_profile import BotProfile
from glyphwerk.bot.journal import LearningJournal


@dataclass(frozen=True)
class BattleProbe:
    """Cursor readings around a directional probe tap (extends #108 with direction awareness)."""

    action_before: int
    move_before: int
    action_after: int
    move_after: int
    probed_direction: str = "down"

    def __post_init__(self) -> None:
        for val in (self.action_before, self.move_before, self.action_after, self.move_after):
            if not 0 <= val <= 3:
                raise ValueError(f"cursor value {val} outside 0..3")
        if self.probed_direction not in ("up", "down", "left", "right"):
            raise ValueError(f"invalid probed_direction: {self.probed_direction!r}")

    @property
    def screen(self) -> str:
        if self.action_after != self.action_before:
            return "action"
        if self.move_after != self.move_before:
            return "moves"
        return "text"

    @property
    def cursor(self) -> int:
        return self.action_after if self.screen == "action" else self.move_after


def probe_direction(action_cursor: int, move_cursor: int) -> str:
    """Choose a 2x2 probe tap that moves the cursor whichever of the two menus is open.

    Same row: up or down. Same column: left or right. On a diagonal no single tap moves both,
    so the move cursor decides, because it is the one that is remembered between turns.
    """
    if not (0 <= action_cursor <= 3 and 0 <= move_cursor <= 3):
        raise ValueError("cursors must be in 0..3")
    if action_cursor // 2 != move_cursor // 2 and action_cursor % 2 == move_cursor % 2:
        return "left" if move_cursor % 2 else "right"
    return "up" if move_cursor >= 2 else "down"


def safe_battle_keys(
    probe: BattleProbe,
    slot: int | None,
    *,
    fight_slot: int = 0,
    double_battle: bool = False,
) -> tuple[str, ...]:
    """Return safe button inputs for one battle step (supports ``slot=None`` Struggle & double battles)."""
    screen = probe.screen
    if screen == "text":
        return ("a",)
    if screen == "action":
        return grid_keys(probe.cursor, fight_slot) + ("a",)
    if slot is None:
        return ("a",)
    keys = grid_keys(probe.cursor, slot) + ("a",)
    if double_battle:
        keys = keys + ("a",)
    return keys


@dataclass(frozen=True)
class ActionCandidate:
    """One candidate overworld action (warp, NPC, trigger, skill, explore)."""

    action_kind: str
    action_id: str
    prior_bonus: float = 0.0
    distance: int = 0
    target_map_key: str = ""


@dataclass(frozen=True)
class NavigationDecision:
    """Chosen overworld action plus scoring diagnostics."""

    action: ActionCandidate | None
    score: float
    skipped_blocked: tuple[str, ...]
    reason: str


@dataclass(frozen=True)
class BattleDecision:
    """Chosen battle step derived from ``BotProfile`` + ``BattleProbe`` + #108 move scorer."""

    screen: str
    chosen_slot: int | None
    keys: tuple[str, ...]
    next_probe_direction: str


class ActionNavigator:
    """Combines ``BotProfile``, ``LearningJournal``, quest targets and ``glyphwerk.bot.battle`` (#108)."""

    def __init__(self, profile: BotProfile, journal: LearningJournal) -> None:
        self.profile = profile
        self.journal = journal

    def _quest_bonus(self, map_key: str, cand: ActionCandidate, active_quest_id: int | None) -> float:
        if active_quest_id is None or self.profile.quest_log is None:
            return 0.0
        target = self.profile.quest_log.target_for(active_quest_id)
        if target is None:
            return 0.0
        if target.target_action_id and cand.action_id == target.target_action_id and map_key == target.target_map_key:
            return target.priority_bonus
        if cand.target_map_key and cand.target_map_key == target.target_map_key:
            return target.priority_bonus
        return 0.0

    def choose_overworld_action(
        self,
        map_key: str,
        candidates: Sequence[ActionCandidate],
        *,
        exploration: float = 1.25,
        active_quest_id: int | None = None,
    ) -> NavigationDecision:
        """Rank candidate actions using UCB1 + optional quest-target boost, skipping auto-blocked loops."""
        skipped: list[str] = []
        scored: list[tuple[float, float, int, str, ActionCandidate]] = []
        for cand in candidates:
            if self.journal.is_blocked(self.profile.profile_id, map_key, cand.action_kind, cand.action_id):
                skipped.append(f"{cand.action_kind}:{cand.action_id}")
                continue
            ucb = self.journal.action_ucb_score(
                self.profile.profile_id,
                map_key,
                cand.action_kind,
                cand.action_id,
                exploration=exploration,
            )
            q_bonus = self._quest_bonus(map_key, cand, active_quest_id)
            effective_prior = cand.prior_bonus + q_bonus
            total = ucb if ucb == float("inf") else ucb + effective_prior - 0.01 * max(0, cand.distance)
            scored.append((total, effective_prior, cand.distance, cand.action_id, cand))
        if not scored:
            return NavigationDecision(
                action=None,
                score=float("-inf"),
                skipped_blocked=tuple(skipped),
                reason="all_candidates_blocked_or_empty",
            )
        scored.sort(key=lambda item: (-item[0], -item[1], item[2], item[3]))
        best = scored[0]
        return NavigationDecision(
            action=best[4],
            score=best[0],
            skipped_blocked=tuple(skipped),
            reason="ucb_novel" if best[0] == float("inf") else "ucb_scored",
        )

    def choose_battle_step(
        self,
        probe: BattleProbe,
        moves: Sequence[Move],
        pp: Sequence[int],
        *,
        defender_types: tuple[str, ...] = (),
        attacker_types: tuple[str, ...] = (),
        chart: Mapping[tuple[str, str], float] | None = None,
        double_battle: bool = False,
    ) -> BattleDecision:
        """Compute one deterministic battle step using #108 ``choose_move`` + profile battle geometry."""
        slot = choose_move(list(moves), list(pp), defender_types, chart=chart, attacker_types=attacker_types)
        keys = safe_battle_keys(
            probe,
            slot,
            fight_slot=self.profile.battle.fight_slot,
            double_battle=double_battle and self.profile.battle.supports_double_battles,
        )
        next_dir = probe_direction(probe.action_after, probe.move_after)
        return BattleDecision(
            screen=probe.screen,
            chosen_slot=slot,
            keys=keys,
            next_probe_direction=next_dir,
        )
