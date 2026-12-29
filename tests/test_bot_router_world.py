"""Synthetic, deterministic tests for glyphwerk.bot.router."""
from __future__ import annotations

from glyphwerk.bot.router import DIRS, LiveFlags, RouteStep, ScriptWarp, WorldGraph

# Invented overworld: four maps, one corridor, one door, one proven script warp,
# one east connection. Banks and map ids are fictional.
HARBOR = (3, 1)
CHAPEL = (3, 2)
MEADOW = (4, 1)
SHRINE = (4, 2)
ISLE = (7, 3)

MAPS = {
    HARBOR: [
        "......",
        "......",
        "......",
    ],
    CHAPEL: [
        "....",
        "....",
        "....",
    ],
    MEADOW: [
        "...",
        "...",
        "...",
    ],
    SHRINE: [
        "...",
        "...",
        "...",
    ],
    ISLE: [
        ".",
    ],
}

# Door on Harbor (4, 1) lands in Chapel (0, 1).
WARPS = {
    (3, 1, 4, 1): (3, 2, 0, 1),
    # Wrong targets: dynamic placeholder and unknown map. Both must be dropped.
    (3, 1, 5, 1): (0, 0, 0, 0),
    (3, 1, 0, 0): (9, 9, 0, 0),
}

CONNECTIONS = {
    MEADOW: [("R", 0, 4, 2)],
}

PROVEN_SCRIPT = ScriptWarp(3, 2, 3, 1, 4, 1, 0, 1, proven=True, open_opcode_path=False)
UNPROVEN_SCRIPT = ScriptWarp(3, 1, 1, 0, 3, 2, 1, 1, proven=False)
OPEN_OPCODE_SCRIPT = ScriptWarp(3, 1, 2, 0, 3, 2, 1, 1, open_opcode_path=True)
PLACEHOLDER_SCRIPT = ScriptWarp(3, 1, 3, 0, 0, 0, 0, 0)
UNKNOWN_MAP_SCRIPT = ScriptWarp(3, 1, 5, 0, 8, 8, 0, 0)

# Ten transitions of the unique shortest route from Harbor (0, 1) to Shrine (0, 1).
# Each row is (start, kind, direction, target).
TEN_TRANSITIONS = (
    ((3, 1, 0, 1), "walk", "R", (3, 1, 1, 1)),
    ((3, 1, 1, 1), "walk", "R", (3, 1, 2, 1)),
    ((3, 1, 2, 1), "walk", "R", (3, 1, 3, 1)),
    ((3, 1, 3, 1), "warp", "R", (3, 2, 0, 1)),
    ((3, 2, 0, 1), "walk", "R", (3, 2, 1, 1)),
    ((3, 2, 1, 1), "walk", "R", (3, 2, 2, 1)),
    ((3, 2, 2, 1), "script_warp", "R", (4, 1, 0, 1)),
    ((4, 1, 0, 1), "walk", "R", (4, 1, 1, 1)),
    ((4, 1, 1, 1), "walk", "R", (4, 1, 2, 1)),
    ((4, 1, 2, 1), "connection", "R", (4, 2, 0, 1)),
)

START = (3, 1, 0, 1)
GOAL = (4, 2, 0, 1)

# NPC on Harbor (1, 0), off the ten-step corridor. Flag 4 is bit 4 of byte 0.
NPC_TILE = (3, 1, 1, 0)
NPC_FLAG = 4
FLAG4_SET_HEX = "10"
FLAG4_UNSET_HEX = "00"


def _graph(*, flags: LiveFlags | None = None, npc: bool = False) -> WorldGraph:
    npc_flags = {NPC_TILE: [NPC_FLAG]} if npc else None
    return WorldGraph(
        MAPS,
        npc_flags=npc_flags,
        warps=WARPS,
        connections=CONNECTIONS,
        script_warps=(
            PROVEN_SCRIPT,
            UNPROVEN_SCRIPT,
            OPEN_OPCODE_SCRIPT,
            PLACEHOLDER_SCRIPT,
            UNKNOWN_MAP_SCRIPT,
        ),
        flags=flags,
    )


def test_dirs_are_the_four_cardinal_steps() -> None:
    assert DIRS == {"D": (0, 1), "U": (0, -1), "L": (-1, 0), "R": (1, 0)}


def test_wrong_warp_targets_are_dropped() -> None:
    graph = _graph()
    assert (3, 1, 4, 1) in graph.warps
    assert graph.warps[(3, 1, 4, 1)] == (3, 2, 0, 1)
    assert (3, 1, 5, 1) not in graph.warps
    assert (3, 1, 0, 0) not in graph.warps


def test_wrong_script_warp_targets_are_rejected_and_reported() -> None:
    graph = _graph()
    assert graph.script_warps[(3, 2, 3, 1)] == (4, 1, 0, 1)
    rejected = {
        (sw.bank, sw.map_id, sw.x, sw.y, sw.dest_bank, sw.dest_map, sw.proven, sw.open_opcode_path)
        for sw in graph.rejected_script_warps
    }
    assert (3, 1, 1, 0, 3, 2, False, False) in rejected
    assert (3, 1, 2, 0, 3, 2, True, True) in rejected
    assert (3, 1, 3, 0, 0, 0, True, False) in rejected
    assert (3, 1, 5, 0, 8, 8, True, False) in rejected
    assert (3, 1, 1, 0) not in graph.script_warps
    assert (3, 1, 2, 0) not in graph.script_warps
    assert (3, 1, 3, 0) not in graph.script_warps
    assert (3, 1, 5, 0) not in graph.script_warps


def test_ten_transitions_have_expected_start_target_and_kind() -> None:
    graph = _graph()
    path = graph.find_path(START, GOAL)
    assert path is not None
    assert len(path) == 10
    assert len(TEN_TRANSITIONS) == 10

    cursor = START
    for index, (step, expected) in enumerate(zip(path, TEN_TRANSITIONS, strict=True)):
        exp_start, exp_kind, exp_dir, exp_target = expected
        assert cursor == exp_start, f"transition {index}: start {cursor} != {exp_start}"
        assert step.kind == exp_kind, f"transition {index}: kind {step.kind} != {exp_kind}"
        assert step.direction == exp_dir, f"transition {index}: dir {step.direction} != {exp_dir}"
        assert step.dest == exp_target, f"transition {index}: target {step.dest} != {exp_target}"
        assert isinstance(step, RouteStep)
        cursor = step.dest

    assert cursor == GOAL
    kinds = [step.kind for step in path]
    assert kinds == [
        "walk",
        "walk",
        "walk",
        "warp",
        "walk",
        "walk",
        "script_warp",
        "walk",
        "walk",
        "connection",
    ]


def test_neighbors_emit_the_same_ten_kinds_from_each_start() -> None:
    graph = _graph()
    for start, kind, direction, target in TEN_TRANSITIONS:
        steps = graph.neighbors(start)
        match = [s for s in steps if s.direction == direction]
        assert len(match) == 1
        assert match[0].kind == kind
        assert match[0].dest == target


def test_find_path_same_start_and_goal_is_empty() -> None:
    assert _graph().find_path(START, START) == []


def test_unreachable_wrong_target_is_detected() -> None:
    graph = _graph()
    wrong_target = (7, 3, 0, 0)
    assert graph.is_walkable(*wrong_target)
    assert graph.find_path(START, wrong_target) is None
    assert graph.find_path(START, (3, 1, 99, 99)) is None


def test_blocked_tile_is_not_walkable() -> None:
    maps = dict(MAPS)
    maps[HARBOR] = ["......", ".#....", "......"]
    graph = WorldGraph(maps, warps=WARPS, connections=CONNECTIONS, script_warps=(PROVEN_SCRIPT,))
    assert graph.is_walkable(3, 1, 1, 1) is False
    assert graph.is_walkable(3, 1, 0, 1) is True
    assert graph.is_walkable(3, 1, -1, 1) is False
    assert graph.is_walkable(9, 9, 0, 0) is False


def test_npc_blocks_when_flags_are_absent() -> None:
    graph = _graph(flags=None, npc=True)
    assert graph.is_npc_blocking(*NPC_TILE) is True
    assert graph.is_walkable(*NPC_TILE) is False


def test_npc_blocks_while_flag_unset_and_clears_when_set() -> None:
    unset = LiveFlags(FLAG4_UNSET_HEX)
    set_ = LiveFlags(FLAG4_SET_HEX)
    assert unset.is_set(NPC_FLAG) is False
    assert set_.is_set(NPC_FLAG) is True

    blocked = _graph(flags=unset, npc=True)
    assert blocked.is_npc_blocking(*NPC_TILE) is True
    assert blocked.is_walkable(*NPC_TILE) is False

    open_ = _graph(flags=set_, npc=True)
    assert open_.is_npc_blocking(*NPC_TILE) is False
    assert open_.is_walkable(*NPC_TILE) is True


def test_flag_zero_npc_always_blocks() -> None:
    graph = WorldGraph(
        MAPS,
        npc_flags={NPC_TILE: [0]},
        flags=LiveFlags(FLAG4_SET_HEX),
    )
    assert graph.is_npc_blocking(*NPC_TILE) is True
    assert graph.is_walkable(*NPC_TILE) is False


def test_unknown_named_flag_keeps_npc_blocking() -> None:
    flags = LiveFlags(overrides={}, flag_ids={})
    assert flags.is_set("FLAG_INVENTED_GATE") is False
    graph = WorldGraph(
        MAPS,
        npc_flags={NPC_TILE: ["FLAG_INVENTED_GATE"]},
        flags=flags,
    )
    assert graph.is_npc_blocking(*NPC_TILE) is True


def test_named_flag_and_override_open_the_tile() -> None:
    named = LiveFlags(FLAG4_SET_HEX, flag_ids={"FLAG_INVENTED_GATE": NPC_FLAG})
    assert named.is_set("FLAG_INVENTED_GATE") is True
    graph = WorldGraph(
        MAPS,
        npc_flags={NPC_TILE: ["FLAG_INVENTED_GATE"]},
        flags=named,
    )
    assert graph.is_walkable(*NPC_TILE) is True

    forced = LiveFlags(FLAG4_UNSET_HEX, overrides={"FLAG_INVENTED_GATE": True})
    assert forced.is_set("FLAG_INVENTED_GATE") is True
    graph2 = WorldGraph(
        MAPS,
        npc_flags={NPC_TILE: ["FLAG_INVENTED_GATE"]},
        flags=forced,
    )
    assert graph2.is_walkable(*NPC_TILE) is True


def test_extended_flag_bitset() -> None:
    # Flag 0x902 is two bits into the extended block: byte 0, bit 2 -> 0x04.
    flags = LiveFlags(ext_hex="04", ext_flag_start=0x900)
    assert flags.is_set(0x902) is True
    assert flags.is_set(0x901) is False
    assert flags.is_set(0) is False


def test_connection_offset_maps_the_landing_tile() -> None:
    maps = {
        (1, 1): ["....", "....", "...."],
        (1, 2): ["....", "....", "...."],
    }
    graph = WorldGraph(maps, connections={(1, 1): [("R", 1, 1, 2)]})
    # From (1,1,3,2) stepping R: tx=0, ty=2-1=1.
    steps = [s for s in graph.neighbors((1, 1, 3, 2)) if s.kind == "connection"]
    assert len(steps) == 1
    assert steps[0].direction == "R"
    assert steps[0].dest == (1, 2, 0, 1)


def test_connection_to_unknown_map_is_ignored() -> None:
    graph = WorldGraph(MAPS, connections={MEADOW: [("R", 0, 8, 8)]})
    steps = graph.neighbors((4, 1, 2, 1))
    assert all(s.kind != "connection" for s in steps)


def test_max_nodes_can_cut_search_short() -> None:
    graph = _graph()
    assert graph.find_path(START, GOAL, max_nodes=1) is None
    assert graph.find_path(START, GOAL, max_nodes=50_000) is not None
