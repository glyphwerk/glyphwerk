"""Synthetic-only tests for generic ``glyphwerk.bot`` modules (#115).

Zero ROMs, zero savestates, zero game text: verifies that two distinct synthetic
hack profiles (CFRU-style and Emerald-style) share identical profile, journal,
bank, navigator, quest-target and Atlas-v0 bridge code.
"""
from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from glyphwerk.bot import (
    ActionCandidate,
    ActionNavigator,
    AtlasRunRecord,
    AttemptRecord,
    BattleProbe,
    BotProfile,
    CoverageSighting,
    JsonlAtlasSink,
    LearningJournal,
    Move,
    StateBank,
    load_bot_profile,
    parse_bot_profile,
    probe_direction,
    safe_battle_keys,
)

SYNTHETIC_PROFILE_CFRU = {
    "profile_id": "synth_hack_alpha_cfru",
    "engine": "cfru",
    "wram": {
        "save_block_1_ptr": "0x03005008",
        "script_lock_byte": "0x03000F9C",
        "main_cb2_ptr": "0x030030F4",
    },
    "party": {
        "party_addr": "0x02024284",
        "party_count_addr": "0x02024029",
        "slot_bytes": 100,
        "max_slots": 6,
    },
    "battle": {
        "battle_flags_addr": "0x02022B4C",
        "action_cursor_addr": "0x02023FF8",
        "move_cursor_addr": "0x02023FFC",
        "fight_slot": 0,
        "supports_double_battles": True,
    },
    "text_logger": {
        "string_var4_addr": "0x02021D18",
        "add_text_printer_addr": "0x08002C48",
        "battle_string_buf_addr": "0x0202298C",
    },
    "story_vars": [
        {"name": "main_story", "var_id": "0x5011", "ram_addr": "0x0203B396", "width_bytes": 2, "role": "story"},
        {"name": "gym_badges", "var_id": "0x0820", "saveblock_offset": "0x0FE0", "width_bytes": 1, "role": "badges"},
    ],
    "quest_log": {
        "active_quest_addr": "0x0203B410",
        "quest_flags_addr": "0x0203B420",
        "quest_count": 16,
        "menu_sequence": ["start", "right", "down", "a"],
        "targets": [
            {"quest_id": 7, "target_map_key": "3.10", "target_action_id": "npc_quest7", "priority_bonus": 5.0},
        ],
    },
    "primary_story_var": "main_story",
    "loop_block_threshold": 3,
}

SYNTHETIC_PROFILE_EMERALD = {
    "profile_id": "synth_hack_beta_bpee",
    "engine": "emerald_bpee",
    "wram": {
        "save_block_1_ptr": "0x03005D8C",
        "script_lock_byte": "0x03000F2C",
        "main_cb2_ptr": "0x030022C4",
    },
    "party": {
        "party_addr": "0x020244EC",
        "party_count_addr": "0x020244E9",
        "slot_bytes": 100,
        "max_slots": 6,
    },
    "battle": {
        "battle_flags_addr": "0x02022FEC",
        "action_cursor_addr": "0x020244A8",
        "move_cursor_addr": "0x020244AC",
        "fight_slot": 0,
        "supports_double_battles": True,
    },
    "text_logger": {
        "string_var4_addr": "0x02021FC4",
        "add_text_printer_addr": "0x08004120",
    },
    "story_vars": [
        {"name": "chapter_state", "var_id": "0x4020", "saveblock_offset": "0x139C", "width_bytes": 2, "role": "story"},
    ],
    "primary_story_var": "chapter_state",
    "loop_block_threshold": 2,
}

SYNTH_CHART = {
    ("grass", "water"): 2.0,
    ("grass", "fire"): 0.5,
    ("normal", "ghost"): 0.0,
    ("normal", "water"): 1.0,
}


class TestBotLaneD(unittest.TestCase):
    def test_profiles_load_validate_quest_log_and_lua_table(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p_path = Path(td) / "alpha.json"
            p_path.write_text(json.dumps(SYNTHETIC_PROFILE_CFRU), encoding="utf-8")
            alpha = load_bot_profile(p_path)
            beta = parse_bot_profile(SYNTHETIC_PROFILE_EMERALD)

        self.assertIsInstance(alpha, BotProfile)
        self.assertEqual(alpha.story_var().var_id, 0x5011)
        self.assertEqual(beta.story_var().var_id, 0x4020)
        self.assertIsNotNone(alpha.quest_log)
        assert alpha.quest_log is not None
        self.assertEqual(alpha.quest_log.target_for(7).target_map_key, "3.10")
        lua_a = alpha.to_wram_lua_dict()
        lua_b = beta.to_wram_lua_dict()
        self.assertEqual(lua_a["battle_action_cursor_addr"], 0x02023FF8)
        self.assertEqual(lua_a["active_quest_addr"], 0x0203B410)
        self.assertEqual(lua_b["battle_action_cursor_addr"], 0x020244A8)

        bad = dict(SYNTHETIC_PROFILE_CFRU, primary_story_var="does_not_exist")
        with self.assertRaises(ValueError):
            parse_bot_profile(bad)

    def test_learning_journal_append_only_and_auto_loop_blocker(self) -> None:
        alpha = parse_bot_profile(SYNTHETIC_PROFILE_CFRU)
        with tempfile.TemporaryDirectory() as td:
            j = LearningJournal(Path(td) / "journal.sqlite", block_threshold=alpha.loop_block_threshold)
            blocks = []
            for i in range(3):
                _, blk = j.record(
                    AttemptRecord(
                        run_id="run_001",
                        profile_id=alpha.profile_id,
                        rom_sha256="abcdef0123456789",
                        map_key="7.0",
                        x=4,
                        y=5,
                        progress_var="main_story",
                        progress_before=20,
                        progress_after=20,
                        action_kind="skill",
                        action_id="heal_at_center",
                        outcome="stall",
                        reward=-0.2,
                        duration_ms=400 + i,
                    )
                )
                blocks.append(blk)

            self.assertIsNone(blocks[0])
            self.assertIsNone(blocks[1])
            self.assertIsNotNone(blocks[2])
            self.assertTrue(j.is_blocked(alpha.profile_id, "7.0", "skill", "heal_at_center"))
            self.assertEqual(j.action_ucb_score(alpha.profile_id, "7.0", "skill", "heal_at_center"), float("-inf"))

            conn = sqlite3.connect(str(j.db_path))
            try:
                with self.assertRaises(sqlite3.IntegrityError):
                    conn.execute("UPDATE bot_journal SET outcome='progress'")
                with self.assertRaises(sqlite3.IntegrityError):
                    conn.execute("DELETE FROM bot_journal")
            finally:
                conn.close()

    def test_state_bank_dedup_atomic_lease_expiry_and_frontier(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            bank = StateBank(Path(td) / "bank.sqlite", lease_sec=60)
            is_new, h1 = bank.register_state(
                state_hash="aaaa1111bbbb2222",
                profile_id="synth_hack_alpha_cfru",
                rom_sha256="1111222233334444",
                map_key="3.0",
                flags_hash="f001",
                progress_key="main_story=1",
                progress_score=1.0,
            )
            self.assertTrue(is_new)
            is_new_dup, h_dup = bank.register_state(
                state_hash="cccc3333dddd4444",
                profile_id="synth_hack_alpha_cfru",
                rom_sha256="1111222233334444",
                map_key="3.0",
                flags_hash="f001",
                progress_key="main_story=1",
                progress_score=1.0,
            )
            self.assertFalse(is_new_dup)
            self.assertEqual(h_dup, h1)

            bank.register_state(
                state_hash="eeee5555ffff6666",
                profile_id="synth_hack_alpha_cfru",
                rom_sha256="1111222233334444",
                map_key="4.10",
                flags_hash="f002",
                progress_key="main_story=5",
                progress_score=5.0,
            )
            frontier = bank.pick_frontier_state("synth_hack_alpha_cfru", "1111222233334444")
            self.assertIsNotNone(frontier)
            assert frontier is not None
            self.assertEqual(frontier.map_key, "4.10")

            self.assertTrue(
                bank.enqueue_job(
                    profile_id="synth_hack_alpha_cfru",
                    rom_sha256="1111222233334444",
                    start_hash="eeee5555ffff6666",
                    target="warp:0",
                    priority=10.0,
                )
            )
            job1 = bank.lease_job("worker_1", now=1000.0)
            self.assertIsNotNone(job1)
            assert job1 is not None
            self.assertIsNone(bank.lease_job("worker_2", now=1030.0))
            job2 = bank.lease_job("worker_2", now=1065.0)
            self.assertIsNotNone(job2)
            assert job2 is not None
            self.assertEqual(job2.job_id, job1.job_id)
            ok_right, new_seen = bank.complete_job(
                job2.job_id, "worker_2", seen_addresses=[(0x123400, "4.10"), (0x123450, "4.10")]
            )
            self.assertTrue(ok_right)
            self.assertEqual(new_seen, 2)

    def test_navigator_quest_boost_loop_block_and_battle_integration(self) -> None:
        alpha = parse_bot_profile(SYNTHETIC_PROFILE_CFRU)
        with tempfile.TemporaryDirectory() as td:
            j = LearningJournal(Path(td) / "alpha.sqlite", block_threshold=alpha.loop_block_threshold)
            nav = ActionNavigator(alpha, j)

            dec_quest = nav.choose_overworld_action(
                "3.10",
                [
                    ActionCandidate("npc", "npc_other", prior_bonus=1.0, distance=1),
                    ActionCandidate("npc", "npc_quest7", prior_bonus=0.5, distance=5),
                ],
                active_quest_id=7,
            )
            self.assertIsNotNone(dec_quest.action)
            assert dec_quest.action is not None
            self.assertEqual(dec_quest.action.action_id, "npc_quest7")

            self.assertEqual(probe_direction(0, 2), "right")
            self.assertEqual(probe_direction(0, 3), "up")
            self.assertEqual(probe_direction(0, 0), "down")

            probe_moves = BattleProbe(action_before=0, move_before=2, action_after=0, move_after=0, probed_direction="up")
            moves = [
                Move("StatusMove", 0, "status", "normal"),
                Move("Tackle", 35, "physical", "normal"),
                Move("LeafMove", 55, "physical", "grass"),
                Move("WeakHit", 20, "physical", "normal"),
            ]
            bdec = nav.choose_battle_step(
                probe_moves,
                moves,
                [10, 35, 25, 20],
                defender_types=("water",),
                attacker_types=("grass",),
                chart=SYNTH_CHART,
                double_battle=True,
            )
            self.assertEqual(bdec.screen, "moves")
            self.assertEqual(bdec.chosen_slot, 2)
            self.assertEqual(bdec.keys, ("down", "a", "a"))
            self.assertEqual(safe_battle_keys(probe_moves, None), ("a",))

    def test_atlas_v0_jsonl_bridge_two_hacks(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            sink = JsonlAtlasSink(Path(td) / "atlas_out")
            for prof, rom_sha, addrs in (
                ("synth_hack_alpha_cfru", "1111222233334444", [0x100000, 0x100040, 0x100000]),
                ("synth_hack_beta_bpee", "5555666677778888", [0x200010, 0x200080, 0x2000F0]),
            ):
                run = AtlasRunRecord(
                    rom_sha256=rom_sha,
                    label=f"probe_{prof}",
                    profile_id=prof,
                    started_at="2026-12-08T15:00:00Z",
                    finished_at="2026-12-08T15:30:00Z",
                )
                sightings = [
                    CoverageSighting(address=a, seen_at="2026-12-08T15:05:00Z", map_key="3.0")
                    for a in addrs
                ]
                metrics = sink.write_run(run, sightings, catalog_total=100, crashes=0)
                out_file = Path(metrics["output_path"])
                lines = [json.loads(line) for line in out_file.read_text(encoding="utf-8").splitlines()]
                self.assertEqual(lines[0]["table"], "run")
                self.assertEqual(lines[0]["kind"], "bot")
                cov_rows = [r for r in lines if r["table"] == "coverage"]
                self.assertEqual(len(cov_rows), len(set(addrs)))
                self.assertEqual(lines[-1]["table"], "evidence")
                self.assertEqual(lines[-1]["result"], "green")
                self.assertTrue(all(r["run"] == run.label and r["text_address"].startswith("0x") for r in cov_rows))

    def test_atlas_bridge_rows_import_into_the_atlas(self) -> None:
        try:
            from glyphwerk.atlas import core as atlas
        except ImportError:
            self.skipTest("glyphwerk.atlas is not on this branch yet (#120)")
        import hashlib

        with tempfile.TemporaryDirectory() as td:
            rom = bytes(0x10000)
            conn = atlas.init(Path(td) / "p.atlas", project="demo", name="Demo", target_language="de")
            atlas.import_rom(conn, "demo", rom, label="EN 1.0", role="base")
            conn.execute(
                "INSERT INTO text (rom_id, address, key, source, status, machine, origin) "
                "VALUES (1, 512, 'hello', 'Hello', 'untranslated', 0, 'manual')")
            conn.commit()
            run = AtlasRunRecord(rom_sha256=hashlib.sha256(rom).hexdigest(), label="bot-1", profile_id="demo",
                                 started_at="2026-12-08T22:00:00Z", finished_at="2026-12-08T22:10:00Z")
            metrics = JsonlAtlasSink(Path(td) / "out").write_run(
                run, [CoverageSighting(address=0x200, seen_at="2026-12-08T22:01:00Z", map_key="1.2", text_key="hello"),
                      CoverageSighting(address=0x220, seen_at="2026-12-08T22:02:00Z")], catalog_total=1)
            lines = Path(metrics["output_path"]).read_text(encoding="utf-8").splitlines()
            try:
                counts = atlas.import_jsonl(conn, "demo", lines, source_name="bot-1")
                rows = conn.execute("SELECT address, text_id FROM coverage ORDER BY address").fetchall()
            finally:
                conn.close()  # Windows cannot remove an open database file
            self.assertEqual((counts["run"], counts["coverage"], counts["evidence"]), (1, 2, 1))
            self.assertEqual([tuple(r) for r in rows], [(0x200, 1), (0x220, None)])


if __name__ == "__main__":
    unittest.main()
