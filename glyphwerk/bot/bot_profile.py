"""Profile-driven bot memory, story-var, quest-log, battle-cursor and menu layout specification.

Replaces game-specific hard-coded addresses or progression variables with a
validated JSON profile. Profiles describe *where* to look, never *what* game
text exists.
"""
from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_.-]{1,63}$")
_VALID_ENGINES = frozenset({"firered_bpre", "cfru", "emerald_bpee", "ruby_axve", "custom"})
_VALID_KEYS = frozenset({"a", "b", "select", "start", "up", "down", "left", "right", "l", "r"})


def _parse_addr(value: Any, name: str, *, allow_none: bool = False) -> int | None:
    if value is None:
        if allow_none:
            return None
        raise ValueError(f"{name} must not be null")
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        raise ValueError(f"{name} must be an integer or hex string, got {type(value).__name__}")
    try:
        parsed = value if isinstance(value, int) else int(value, 0)
    except ValueError as exc:
        raise ValueError(f"{name} is not a valid integer: {value!r}") from exc
    if not 0 <= parsed <= 0xFFFFFFFF:
        raise ValueError(f"{name} out of 32-bit range: {parsed:#x}")
    return parsed


def _parse_pos_int(value: Any, name: str, *, minimum: int = 1, maximum: int = 0x100000) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be an integer")
    if not minimum <= value <= maximum:
        raise ValueError(f"{name} must be in {minimum}..{maximum}, got {value}")
    return value


def _keep_addr(spec: Any, field_name: str, name: str, *, allow_none: bool = False) -> None:
    """Check an address of a frozen spec and store it as a number; hex strings are accepted."""
    object.__setattr__(spec, field_name, _parse_addr(getattr(spec, field_name), name, allow_none=allow_none))


@dataclass(frozen=True)
class StoryVarSpec:
    """One named progression variable or flag counter tracked by the bot."""

    name: str
    var_id: int
    ram_addr: int | None = None
    saveblock_offset: int | None = None
    width_bytes: int = 2
    role: str = "story"

    def __post_init__(self) -> None:
        if not _ID_RE.fullmatch(self.name):
            raise ValueError(f"Invalid story var name: {self.name!r}")
        if not 0 <= self.var_id <= 0xFFFF:
            raise ValueError(f"var_id out of 16-bit range: {self.var_id}")
        if self.width_bytes not in (1, 2, 4):
            raise ValueError(f"width_bytes must be 1, 2 or 4, got {self.width_bytes}")
        if self.ram_addr is None and self.saveblock_offset is None:
            raise ValueError(f"StoryVarSpec {self.name!r} needs ram_addr or saveblock_offset")
        _keep_addr(self, "ram_addr", f"{self.name}.ram_addr", allow_none=True)
        _keep_addr(self, "saveblock_offset", f"{self.name}.saveblock_offset", allow_none=True)


@dataclass(frozen=True)
class QuestTargetSpec:
    """One navigation target linked to a numeric quest or mission-log ID."""

    quest_id: int
    target_map_key: str
    target_action_id: str | None = None
    priority_bonus: float = 2.5

    def __post_init__(self) -> None:
        if isinstance(self.quest_id, bool) or self.quest_id < 0:
            raise ValueError(f"quest_id must be >= 0, got {self.quest_id!r}")
        if not self.target_map_key.strip():
            raise ValueError("target_map_key must not be empty")


@dataclass(frozen=True)
class QuestLogSpec:
    """Optional quest-table / mission-log memory & navigation layout."""

    active_quest_addr: int | None = None
    quest_flags_addr: int | None = None
    quest_count: int = 0
    menu_sequence: tuple[str, ...] = ()
    targets: tuple[QuestTargetSpec, ...] = ()

    def __post_init__(self) -> None:
        _keep_addr(self, "active_quest_addr", "quest_log.active_quest_addr", allow_none=True)
        _keep_addr(self, "quest_flags_addr", "quest_log.quest_flags_addr", allow_none=True)
        if isinstance(self.quest_count, bool) or self.quest_count < 0:
            raise ValueError(f"quest_log.quest_count must be >= 0, got {self.quest_count!r}")
        for key in self.menu_sequence:
            if key not in _VALID_KEYS:
                raise ValueError(f"quest_log.menu_sequence has invalid key {key!r}")

    def target_for(self, quest_id: int) -> QuestTargetSpec | None:
        for item in self.targets:
            if item.quest_id == quest_id:
                return item
        return None


@dataclass(frozen=True)
class PartyLayoutSpec:
    """Memory layout for ``glyphwerk.bot.party.read_party``."""

    party_addr: int
    party_count_addr: int
    slot_bytes: int = 100
    max_slots: int = 6

    def __post_init__(self) -> None:
        _keep_addr(self, "party_addr", "party.party_addr")
        _keep_addr(self, "party_count_addr", "party.party_count_addr")
        _parse_pos_int(self.slot_bytes, "party.slot_bytes", minimum=32, maximum=512)
        _parse_pos_int(self.max_slots, "party.max_slots", minimum=1, maximum=6)


@dataclass(frozen=True)
class BattleMenuSpec:
    """Addresses & menu geometry for ``glyphwerk.bot.battle`` (#108)."""

    battle_flags_addr: int
    action_cursor_addr: int
    move_cursor_addr: int
    grid_cols: int = 2
    grid_rows: int = 2
    fight_slot: int = 0
    supports_double_battles: bool = True

    def __post_init__(self) -> None:
        _keep_addr(self, "battle_flags_addr", "battle.battle_flags_addr")
        _keep_addr(self, "action_cursor_addr", "battle.action_cursor_addr")
        _keep_addr(self, "move_cursor_addr", "battle.move_cursor_addr")
        if self.grid_cols != 2 or self.grid_rows != 2:
            raise ValueError("Only 2x2 Gen-3 battle menus are supported currently")
        if not 0 <= self.fight_slot <= 3:
            raise ValueError(f"fight_slot must be 0..3, got {self.fight_slot}")


@dataclass(frozen=True)
class MenuSpec:
    """Key sequences for standard overworld menus (start, save, options)."""

    open_start_key: str = "start"
    confirm_key: str = "a"
    cancel_key: str = "b"
    save_sequence: tuple[str, ...] = ("start", "down", "down", "down", "down", "a")
    options_sequence: tuple[str, ...] = ("start", "down", "down", "down", "down", "down", "a")

    def __post_init__(self) -> None:
        for field_name, key in (
            ("open_start_key", self.open_start_key),
            ("confirm_key", self.confirm_key),
            ("cancel_key", self.cancel_key),
        ):
            if key not in _VALID_KEYS:
                raise ValueError(f"menus.{field_name} has invalid key {key!r}")
        for seq_name, seq in (
            ("save_sequence", self.save_sequence),
            ("options_sequence", self.options_sequence),
        ):
            for k in seq:
                if k not in _VALID_KEYS:
                    raise ValueError(f"menus.{seq_name} has invalid key {k!r}")


@dataclass(frozen=True)
class TextLoggerSpec:
    """Optional breakpoint/buffer hooks for runtime text capture."""

    string_var4_addr: int
    add_text_printer_addr: int | None = None
    battle_string_buf_addr: int | None = None

    def __post_init__(self) -> None:
        _keep_addr(self, "string_var4_addr", "text_logger.string_var4_addr")
        _keep_addr(self, "add_text_printer_addr", "text_logger.add_text_printer_addr", allow_none=True)
        _keep_addr(self, "battle_string_buf_addr", "text_logger.battle_string_buf_addr", allow_none=True)


@dataclass(frozen=True)
class BotProfile:
    """Generic ROM-agnostic bot profile (no ROM bytes, no game text)."""

    profile_id: str
    engine: str
    wram: Mapping[str, int]
    party: PartyLayoutSpec
    battle: BattleMenuSpec
    text_logger: TextLoggerSpec
    story_vars: tuple[StoryVarSpec, ...] = ()
    menus: MenuSpec = field(default_factory=MenuSpec)
    quest_log: QuestLogSpec | None = None
    primary_story_var: str | None = None
    loop_block_threshold: int = 3

    def __post_init__(self) -> None:
        if not _ID_RE.fullmatch(self.profile_id):
            raise ValueError(f"Invalid profile_id: {self.profile_id!r}")
        if self.engine not in _VALID_ENGINES:
            raise ValueError(f"Unknown engine {self.engine!r}; expected one of {sorted(_VALID_ENGINES)}")
        _parse_pos_int(self.loop_block_threshold, "loop_block_threshold", minimum=1, maximum=100)
        object.__setattr__(self, "wram", {key: _parse_addr(value, f"wram.{key}") for key, value in self.wram.items()})
        names = [sv.name for sv in self.story_vars]
        if len(names) != len(set(names)):
            raise ValueError("Duplicate story_vars names in BotProfile")
        if self.primary_story_var is not None and self.primary_story_var not in names:
            raise ValueError(
                f"primary_story_var {self.primary_story_var!r} not declared in story_vars ({names})"
            )

    def story_var(self, name: str | None = None) -> StoryVarSpec | None:
        target = name or self.primary_story_var
        if target is None:
            return self.story_vars[0] if self.story_vars else None
        for sv in self.story_vars:
            if sv.name == target:
                return sv
        raise KeyError(f"Unknown story var {target!r} in profile {self.profile_id!r}")

    def to_wram_lua_dict(self) -> dict[str, int]:
        """Flat integer dictionary suitable for ``BOT_WRAM`` in mGBA Lua harnesses."""
        out = dict(self.wram)
        out["battle_flags_addr"] = self.battle.battle_flags_addr
        out["battle_action_cursor_addr"] = self.battle.action_cursor_addr
        out["battle_move_cursor_addr"] = self.battle.move_cursor_addr
        out["party_addr"] = self.party.party_addr
        out["party_count_addr"] = self.party.party_count_addr
        out["string_var4_addr"] = self.text_logger.string_var4_addr
        if self.text_logger.add_text_printer_addr is not None:
            out["add_text_printer_addr"] = self.text_logger.add_text_printer_addr
        if self.text_logger.battle_string_buf_addr is not None:
            out["battle_string_buf_addr"] = self.text_logger.battle_string_buf_addr
        if self.quest_log is not None:
            if self.quest_log.active_quest_addr is not None:
                out["active_quest_addr"] = self.quest_log.active_quest_addr
            if self.quest_log.quest_flags_addr is not None:
                out["quest_flags_addr"] = self.quest_log.quest_flags_addr
        return out


def parse_bot_profile(raw: Mapping[str, Any]) -> BotProfile:
    """Validate and construct a ``BotProfile`` from a decoded JSON mapping."""
    if not isinstance(raw, Mapping):
        raise ValueError("Bot profile must be a JSON object")
    profile_id = str(raw.get("profile_id", "")).strip()
    engine = str(raw.get("engine", "firered_bpre")).strip()

    wram_raw = raw.get("wram") or raw.get("wram_bpre") or {}
    if not isinstance(wram_raw, Mapping):
        raise ValueError("wram must be an object")
    wram: dict[str, int] = {}
    for k, v in wram_raw.items():
        if v is None:
            continue
        parsed = _parse_addr(v, f"wram.{k}")
        assert parsed is not None
        wram[str(k)] = parsed

    party_raw = raw.get("party")
    if not isinstance(party_raw, Mapping):
        raise ValueError("Bot profile requires a 'party' object")
    party = PartyLayoutSpec(
        party_addr=_parse_addr(party_raw.get("party_addr"), "party.party_addr"),  # type: ignore[arg-type]
        party_count_addr=_parse_addr(party_raw.get("party_count_addr"), "party.party_count_addr"),  # type: ignore[arg-type]
        slot_bytes=int(party_raw.get("slot_bytes", 100)),
        max_slots=int(party_raw.get("max_slots", 6)),
    )

    battle_raw = raw.get("battle")
    if not isinstance(battle_raw, Mapping):
        raise ValueError("Bot profile requires a 'battle' object")
    battle = BattleMenuSpec(
        battle_flags_addr=_parse_addr(battle_raw.get("battle_flags_addr"), "battle.battle_flags_addr"),  # type: ignore[arg-type]
        action_cursor_addr=_parse_addr(battle_raw.get("action_cursor_addr"), "battle.action_cursor_addr"),  # type: ignore[arg-type]
        move_cursor_addr=_parse_addr(battle_raw.get("move_cursor_addr"), "battle.move_cursor_addr"),  # type: ignore[arg-type]
        grid_cols=int(battle_raw.get("grid_cols", 2)),
        grid_rows=int(battle_raw.get("grid_rows", 2)),
        fight_slot=int(battle_raw.get("fight_slot", 0)),
        supports_double_battles=bool(battle_raw.get("supports_double_battles", True)),
    )

    tl_raw = raw.get("text_logger")
    if not isinstance(tl_raw, Mapping):
        raise ValueError("Bot profile requires a 'text_logger' object")
    text_logger = TextLoggerSpec(
        string_var4_addr=_parse_addr(tl_raw.get("string_var4_addr"), "text_logger.string_var4_addr"),  # type: ignore[arg-type]
        add_text_printer_addr=_parse_addr(
            tl_raw.get("add_text_printer_addr"), "text_logger.add_text_printer_addr", allow_none=True
        ),
        battle_string_buf_addr=_parse_addr(
            tl_raw.get("battle_string_buf_addr"), "text_logger.battle_string_buf_addr", allow_none=True
        ),
    )

    sv_list: list[StoryVarSpec] = []
    for item in raw.get("story_vars") or ():
        if not isinstance(item, Mapping):
            raise ValueError("story_vars entries must be objects")
        sv_list.append(
            StoryVarSpec(
                name=str(item.get("name", "")).strip(),
                var_id=_parse_addr(item.get("var_id"), "story_vars[].var_id"),  # type: ignore[arg-type]
                ram_addr=_parse_addr(item.get("ram_addr"), "story_vars[].ram_addr", allow_none=True),
                saveblock_offset=_parse_addr(
                    item.get("saveblock_offset"), "story_vars[].saveblock_offset", allow_none=True
                ),
                width_bytes=int(item.get("width_bytes", 2)),
                role=str(item.get("role", "story")),
            )
        )

    menus_raw = raw.get("menus") or {}
    if not isinstance(menus_raw, Mapping):
        raise ValueError("menus must be an object")
    menus = MenuSpec(
        open_start_key=str(menus_raw.get("open_start_key", "start")),
        confirm_key=str(menus_raw.get("confirm_key", "a")),
        cancel_key=str(menus_raw.get("cancel_key", "b")),
        save_sequence=tuple(str(k) for k in menus_raw.get("save_sequence", MenuSpec.save_sequence)),
        options_sequence=tuple(str(k) for k in menus_raw.get("options_sequence", MenuSpec.options_sequence)),
    )

    quest_log: QuestLogSpec | None = None
    ql_raw = raw.get("quest_log")
    if ql_raw is not None:
        if not isinstance(ql_raw, Mapping):
            raise ValueError("quest_log must be an object")
        targets = tuple(
            QuestTargetSpec(
                quest_id=int(t["quest_id"]),
                target_map_key=str(t["target_map_key"]),
                target_action_id=t.get("target_action_id"),
                priority_bonus=float(t.get("priority_bonus", 2.5)),
            )
            for t in ql_raw.get("targets") or ()
        )
        quest_log = QuestLogSpec(
            active_quest_addr=_parse_addr(ql_raw.get("active_quest_addr"), "quest_log.active_quest_addr", allow_none=True),
            quest_flags_addr=_parse_addr(ql_raw.get("quest_flags_addr"), "quest_log.quest_flags_addr", allow_none=True),
            quest_count=int(ql_raw.get("quest_count", 0)),
            menu_sequence=tuple(str(k) for k in ql_raw.get("menu_sequence") or ()),
            targets=targets,
        )

    return BotProfile(
        profile_id=profile_id,
        engine=engine,
        wram=wram,
        party=party,
        battle=battle,
        text_logger=text_logger,
        story_vars=tuple(sv_list),
        menus=menus,
        quest_log=quest_log,
        primary_story_var=raw.get("primary_story_var"),
        loop_block_threshold=int(raw.get("loop_block_threshold", 3)),
    )


def load_bot_profile(path: str | Path) -> BotProfile:
    """Load and validate a ``BotProfile`` from a JSON file."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return parse_bot_profile(data)
