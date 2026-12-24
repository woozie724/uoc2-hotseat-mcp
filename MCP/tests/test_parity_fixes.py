"""Regression tests for the parity follow-up: details, history, undo and batch trucks."""

from __future__ import annotations

import importlib.util
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
DOMAIN_PATH = ROOT / "bridge" / "domain.py"


def load_domain():
    spec = importlib.util.spec_from_file_location("_uoc2_mcp_parity_domain_test", DOMAIN_PATH)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module.__dict__


D = load_domain()


class FakeLocale:
    def get(self, key, *args):
        return f"name:{key}"

    def has_str_id(self, key):
        return str(key).startswith("id_")


APP = types.SimpleNamespace(locale=FakeLocale())


class View:
    view_faction = "allies"
    phasing_faction = "allies"
    turn = 2
    phase = 0

    def __init__(self, units=None):
        self.units = list(units or [])
        self.turns = 5

    def get_visible_units(self):
        return list(self.units)

    def get_visible_hqs(self):
        return []


def make_unit(uid: int, uv=(1, 2)) -> types.SimpleNamespace:
    return types.SimpleNamespace(
        id=uid,
        faction="allies",
        name_brief="id_unit",
        type="inf",
        type_brief="id_inf",
        uv=uv,
        hq_id=9,
        act_st=3,
        max_st=5,
        sup_st=0,
        attack=4,
        defense=5,
        armor=1,
        armor_def=False,
        movement="infantry",
        mp=2,
        move=3,
        exp=2,
        xp=200,
        entr=1,
        in_supply_standard=True,
        in_hq_range=True,
        oversupply=False,
        supply_dump=False,
        phasing=True,
        losses=0,
        retreated=0,
        supply=3,
        supplied_by=4,
        specs=[
            types.SimpleNamespace(
                type="recon",
                name_brief="id_recon",
                name_full="id_recon_full",
                nationality="us",
                idx=0,
                active=True,
                attack=1,
                defense=1,
                armor=0,
                artillery=0,
                flags=["recon"],
                captured=False,
            )
        ],
        weak=True,
        ap=2,
        ap_start_turn=True,
        max_spec=3,
        equipment="trucks",
        equipment_q=2,
        loss_queue=[{"active": True, "spec": None, "idx": None}],
        orig_movement="infantry",
        xmove=1,
        xmove_motor_pool=2,
        motor_pool=None,
        ppa_type=None,
        nationality="us",
        desc_unit_type="infantry",
        can_make_recon_in_force=lambda: True,
    )


class DetailTests(unittest.TestCase):
    def test_unit_detail_includes_human_sheet_fields(self):
        unit = make_unit(1)
        result = D["_unit_summary"](APP, View([unit]), unit, detail=True)
        self.assertTrue(result["weak"])
        self.assertEqual(result["action_points"], 2)
        self.assertTrue(result["action_points_at_start"])
        self.assertEqual(result["max_specialists"], 3)
        self.assertEqual(result["equipment"], "trucks")
        self.assertEqual(result["equipment_quality"], 2)
        self.assertEqual(result["loss_queue"][0]["active"], True)
        self.assertEqual(result["movement_type"], "infantry")
        self.assertEqual(result["original_movement_type"], "infantry")
        self.assertEqual(result["extended_movement"], 1)
        self.assertEqual(result["extended_movement_with_motor_pool"], 2)
        self.assertTrue(result["recon_in_force_available"])
        self.assertEqual(result["specialists"][0]["full_name"], "name:id_recon_full")
        self.assertEqual(result["specialists"][0]["index"], 0)

    def test_hq_detail_exposes_sheet_fields_and_reads_action_flags(self):
        hq = types.SimpleNamespace(
            id=9,
            faction="allies",
            name_brief="id_hq",
            name_full="id_hq_full",
            name_super_brief="id_hq_short",
            template="us_hq",
            uv=(5, 6),
            general_data=types.SimpleNamespace(name_brief="id_general"),
            general="general",
            general_full="id_general_full",
            nationality="us",
            cp=3,
            max_cp=8,
            max_cp_sup=False,
            xp=150,
            xp_target=400,
            supply=4,
            fixed_range=None,
            mp_range=9,
            mp_movement=8,
            mp_rail=11,
            fixed_movement=None,
            prisoners=12,
            loss_count=7,
            number_of_xs=4,
            fp_max_steps=15,
            branch_levels={"operations": {"level": 3, "suppressed": 0}},
            motor_pool_flag=False,
            intels_revealed=2,
            trucks=2,
            persistent=True,
            overrun=False,
            phasing=True,
            moved=False,
            in_deployment_phase=False,
            has_action_flag=lambda base, flag: (base, flag)
            == ("transfer", "super_transfer"),
        )
        result = D["_hq_summary"](APP, View(), hq)
        self.assertEqual(result["full_name"], "name:id_hq_full")
        self.assertEqual(result["general_full_name"], "name:id_general_full")
        self.assertEqual(result["xp"], 150)
        self.assertEqual(result["xp_target"], 400)
        self.assertEqual(result["prisoners"], 12)
        self.assertEqual(result["loss_count"], 7)
        self.assertEqual(result["supply_range"], 9)
        self.assertEqual(result["branch_levels"]["operations"]["level"], 3)
        self.assertEqual(result["action_flags"], ["super_transfer"])
        self.assertEqual(D["_hq_action_variant"](hq, "transfer"), "super_transfer")
        self.assertIsNone(D["_hq_action_variant"](hq, "supply_dump"))

    def test_objective_details_include_condition_model_reward_and_score(self):
        obj = types.SimpleNamespace(
            id=4,
            name_brief="id_obj",
            name_full="id_obj_full",
            description="Hold for three turns",
            primary=False,
            faction="axis",
            player_faction="allies",
            uv=(3, 4),
            model=types.SimpleNamespace(type="take_hold", turns=3, hold=-1),
            turns=3,
            captured=False,
            failed=False,
            earned=20,
            _points_now=(20, 10),
            _total_score=20,
            reward=types.SimpleNamespace(type="token", token="B"),
        )
        result = D["_objective_summary"](APP, obj)
        self.assertEqual(result["description"], "name:Hold for three turns")
        self.assertEqual(result["reward"], {"type": "token", "token": "B"})
        self.assertEqual(result["model"]["type"], "take_hold")
        self.assertEqual(result["earned"], 20)
        self.assertEqual(result["total_score"], 20)

    def test_combat_summary_keeps_native_explanations_and_modifiers(self):
        odds = types.SimpleNamespace(
            att_total=20,
            dfe_total=12,
            att_killed=0,
            att_suppressed=1,
            dfe_killed=2,
            dfe_suppressed=0,
            att=types.SimpleNamespace(id=7),
            dfe=types.SimpleNamespace(id=8),
            information=[types.SimpleNamespace(name_id="id_armor_shift", params=(-1, "forest"))],
            conditions=[types.SimpleNamespace(name_id="id_no_attack", params=())],
            armor_shifts={"attacker": -1},
            terrain_shifts={"forest": 1},
            combined_arms=0.25,
            _gamelike=object(),
        )
        result = D["_combat_summary"](APP, odds)
        self.assertEqual(result["native_details"]["armor_shifts"], {"attacker": -1})
        self.assertEqual(result["native_details"]["combined_arms"], 0.25)
        self.assertEqual(result["information"][0]["params"], [-1, "forest"])
        self.assertEqual(result["conditions"][0]["name_id"], "id_no_attack")
        self.assertNotIn("att", result["native_details"])
        self.assertNotIn("dfe", result["native_details"])
        self.assertNotIn("_gamelike", result["native_details"])


class CommandTests(unittest.TestCase):
    def test_set_trucks_normalises_atomic_change_list(self):
        self.assertEqual(
            D["_normalise_set_trucks"](
                {
                    "kind": "set_trucks",
                    "changes": [
                        {"uv": [3, 4], "delta": 1},
                        {"uv": [5, 6], "delta": -2},
                    ],
                }
            ),
            [((3, 4), 1), ((5, 6), -2)],
        )
        self.assertEqual(
            D["_normalise_set_trucks"](
                {"kind": "set_trucks", "trucks": [[[3, 4], 2], [[5, 6], -1]]}
            ),
            [((3, 4), 2), ((5, 6), -1)],
        )
        for bad in (
            {"kind": "set_trucks", "changes": []},
            {"kind": "set_trucks", "changes": [{"uv": [3, 4], "delta": 0}]},
            {
                "kind": "set_trucks",
                "changes": [{"uv": [3, 4], "delta": 1}, {"uv": [3, 4], "delta": 1}],
            },
        ):
            with self.assertRaises(D["DomainError"]):
                D["_normalise_set_trucks"](bad)

    def test_set_trucks_preview_falls_back_to_structural_json_outside_game(self):
        view = View()
        view.turn = 1
        view.phase = 0
        view._game = types.SimpleNamespace(ar_ord=2)
        result = D["_preview_set_trucks"](
            view,
            {"kind": "set_trucks", "changes": [{"uv": [3, 4], "delta": 1}]},
        )
        self.assertTrue(result["legal"])
        self.assertTrue(result["native_checked"] is False)
        self.assertEqual(result["changes"], [{"uv": [3, 4], "delta": 1}])
        self.assertEqual(result["net_truck_change"], 1)

    def test_set_trucks_native_preview_only_checks_and_never_mutates_game(self):
        class FakeGame:
            def __init__(self):
                self.ar_ord = 153
                self.mutating_action_called = False

            def action_set_trucks(self, trucks):
                # The broken preview called this Game.action_* wrapper, which
                # applies the action and advances ar_ord before failing on the
                # returned tuple. It must never be reached by a preview.
                self.mutating_action_called = True
                self.ar_ord += 1
                raise AssertionError("preview called the mutating action wrapper")

        class NativeView(View):
            turn = 3
            phase = 0

            def __init__(self):
                super().__init__()
                self._game = FakeGame()

            def is_in_deployment_phase(self):
                return False

        checked = []

        class FakeSetTrucks:
            def __init__(self, raw, in_deployment, complete=False):
                self.raw = raw
                self.in_deployment = in_deployment
                self.complete = complete

            def check_action(self, game):
                checked.append((self.raw.trucks, self.in_deployment, self.complete, game.ar_ord))

        modules = {}
        for name in ("uoc2", "uoc2.state", "uoc2.state.game", "uoc2.state.game.actions"):
            modules[name] = types.ModuleType(name)
        modules["uoc2"].state = modules["uoc2.state"]
        modules["uoc2.state"].game = modules["uoc2.state.game"]
        modules["uoc2.state.game"].actions = modules["uoc2.state.game.actions"]
        modules["uoc2.state.game.actions"].ar_type_2_class = {"set_trucks": FakeSetTrucks}

        view = NativeView()
        action = {"kind": "set_trucks", "changes": [{"uv": [3, 4], "delta": 1}]}
        with patch.dict(sys.modules, modules):
            result = D["_preview_set_trucks"](view, action)
        self.assertTrue(result["legal"])
        self.assertTrue(result["native_checked"])
        self.assertTrue(result["read_only"])
        self.assertEqual(result["revision"], "3:0:153")
        self.assertEqual(checked, [([((3, 4), 1)], False, False, 153)])
        self.assertEqual(view._game.ar_ord, 153)
        self.assertFalse(view._game.mutating_action_called)
        self.assertIn("Nothing was applied", result["explanation"])

    def test_execute_undo_uses_slot_and_summarises_state_reversal(self):
        old_unit = make_unit(1, uv=(1, 2))
        new_unit = make_unit(1, uv=(1, 3))
        state = {"unit": old_unit}

        class AfterView(View):
            def get_visible_units(self):
                return [new_unit]

        after_view = AfterView()
        holder = {"value": None}

        class Ctrl:
            game_proxy = types.SimpleNamespace(
                undo_action_object=None
            )

            def slot_undo(self):
                holder["value"] = type(
                    "Action", (), {"ar_type": "move", "ar_ord": 7, "huge": "x" * 100000}
                )()
                self.game_proxy.undo_action_object = holder["value"]
                state["unit"].uv = (1, 2)

        ctrl = Ctrl()
        old_view = View([old_unit])
        old_view._game = types.SimpleNamespace(ar_ord=6)
        after_view._game = types.SimpleNamespace(ar_ord=6)
        original = D["_view"]
        D["_view"] = lambda proxy, faction: after_view
        try:
            result = D["_execute_undo"](APP, ctrl, old_view)
        finally:
            D["_view"] = original
        self.assertEqual(result["action_type"], "undo")
        self.assertEqual(result["action_record"]["undone_action_type"], "move")
        self.assertEqual(result["changed_units"][0]["changes"]["uv"], {"from": [1, 2], "to": [1, 3]})
        self.assertIn("Undid the most recent undoable action (move)", result["summary"])
        self.assertNotIn("huge", str(result))
        event = D["semantic_events"](result)[0]
        self.assertEqual(event["type"], "undo")


class StrikeReportingTests(unittest.TestCase):
    def _run(self, *, after_act_st=7, after_sup_st=0, suppressed=1):
        target = make_unit(225, uv=(3, 4))
        target.faction = "axis"
        target.name_brief = "id_ss12"
        target.act_st, target.sup_st = 7, 0
        after_target = make_unit(225, uv=(3, 4))
        after_target.faction = "axis"
        after_target.name_brief = "id_ss12"
        after_target.act_st, after_target.sup_st = after_act_st, after_sup_st

        before_view = View([target])
        before_view.get_weather_data = lambda: {(3, 4): "mud"}
        before_view._game = types.SimpleNamespace(ar_ord=445)
        after_view = View([after_target])
        after_view.get_weather_data = lambda: {(3, 4): "mud"}
        after_view._game = types.SimpleNamespace(ar_ord=446)
        record = types.SimpleNamespace(
            ar_type="air_attack",
            dfe_id=225,
            killed=0,
            suppressed=suppressed,
            stragglers=0,
            destr=False,
        )
        changes = types.SimpleNamespace(events={})

        class Ctrl:
            game_proxy = object()

            def play_game_action(self, action_func, *args, **kwargs):
                return record, changes

        with patch.dict(D, {"_view": lambda proxy, faction: after_view}):
            return D["_execute_and_summarise"](APP, Ctrl(), before_view, lambda: None)

    def test_nonzero_native_outcome_without_unit_change_keeps_name_and_flags_discrepancy(self):
        result = self._run(after_act_st=7, after_sup_st=0, suppressed=1)
        target = result["target"]
        self.assertEqual(target["name"], "name:id_ss12")
        self.assertEqual(result["target_name"], "name:id_ss12")
        self.assertEqual(target["unit_id"], 225)
        self.assertEqual(target["before"], target["after"])
        self.assertTrue(target["native_outcome_nonzero"])
        self.assertFalse(target["observed_state_change"])
        self.assertEqual(
            target["effect_consistency"],
            "native_nonzero_outcome_but_no_observed_target_state_change",
        )
        self.assertEqual(target["weather_at_target"], "mud")
        self.assertTrue(target["attempt_recorded"])
        self.assertFalse(result["observed_effect"])
        self.assertEqual(result["changed_units"], [])
        event = D["semantic_events"](result)[0]
        # Previously this was null because semantic_events looked only in
        # changed_units; no state change must not erase the target's identity.
        self.assertEqual(event["target_name"], "name:id_ss12")
        self.assertFalse(event["observed_state_change"])
        self.assertFalse(event["observed_effect"])
        self.assertTrue(event["native_outcome_nonzero"])
        self.assertEqual(event["effect_consistency"], target["effect_consistency"])
        self.assertIn("native record reported", event["summary"])
        self.assertIn("no visible target state change", event["summary"])
        self.assertNotIn("struck", event["summary"])

    def test_zero_native_outcome_is_an_observed_no_change_result_not_decoding_failure(self):
        result = self._run(after_act_st=7, after_sup_st=0, suppressed=0)
        target = result["target"]
        self.assertFalse(target["native_outcome_nonzero"])
        self.assertFalse(target["observed_state_change"])
        self.assertEqual(
            target["effect_consistency"],
            "native_zero_outcome_no_observed_target_state_change",
        )
        self.assertEqual(result["target_name"], "name:id_ss12")
        event = D["semantic_events"](result)[0]
        self.assertEqual(event["target_name"], "name:id_ss12")
        self.assertFalse(event["native_outcome_nonzero"])
        self.assertIn("randomized result table", result["outcome_note"])
        self.assertIn("not an MCP decoding failure", result["outcome_note"])
        self.assertIn("native outcome was all zero", event["summary"])
        self.assertIn("no visible target state changed", event["summary"])

    def test_applied_native_outcome_reports_observed_target_change(self):
        result = self._run(after_act_st=6, after_sup_st=1, suppressed=1)
        target = result["target"]
        self.assertTrue(target["native_outcome_nonzero"])
        self.assertTrue(target["observed_state_change"])
        self.assertEqual(target["effect_consistency"], "native_outcome_with_observed_target_change")
        self.assertEqual(target["after"]["steps"], 6)
        self.assertEqual(target["after"]["steps_suppressed"], 1)
        self.assertTrue(result["observed_effect"])
        self.assertEqual(result["changed_units"][0]["id"], 225)
        event = D["semantic_events"](result)[0]
        self.assertEqual(event["target_name"], "name:id_ss12")
        self.assertIn("struck enemy unit 225", event["summary"])


class HistoryTests(unittest.TestCase):
    def test_opponent_history_is_redacted_and_own_route_is_normalised(self):
        redacted = D["_public_history_record"](
            types.SimpleNamespace(ar_ord=4, ar_type="move", unit_id=1, route=[[1, 2], [3, 4]]),
            own=False,
            turn=2,
            phase=0,
        )
        self.assertEqual(redacted["visibility"], "opponent_redacted")
        self.assertEqual(redacted["record"], {"ar_ord": 4, "redacted": True})
        self.assertNotIn("route", redacted["record"])

        own = D["_public_history_record"](
            types.SimpleNamespace(ar_ord=5, ar_type="move", unit_id=1, route=["[1, 2]", "(3, 4)"]),
            own=True,
            turn=2,
            phase=0,
        )
        self.assertEqual(own["visibility"], "own_action")
        self.assertEqual(own["record"]["route"], [[1, 2], [3, 4]])
        self.assertEqual(own["turn"], 2)

    def test_fallback_history_uses_current_ar_list_without_history_proxy(self):
        record = types.SimpleNamespace(ar_ord=1, ar_type="move", unit_id=1, route=["[1, 2]", "[1, 3]"])
        view = View()
        view._game = types.SimpleNamespace(
            ar_list=[types.SimpleNamespace(ar_ord=0, ar_type="start_turn"), record],
            get_unit=lambda uid: types.SimpleNamespace(faction="allies") if int(uid) == 1 else None,
        )
        result = D["_history_from_view"](APP, view, limit=50)
        self.assertEqual(result["source"], "current_ar_list")
        self.assertEqual([item["ordinal"] for item in result["records"]], [0, 1])
        self.assertEqual(result["records"][1]["record"]["route"], [[1, 2], [1, 3]])
        self.assertEqual(result["mode"], "fog_safe")
        self.assertTrue(result["fog_redacted"])
        self.assertFalse(result["complete"])

    def test_finished_history_reveals_complete_timeline_for_both_sides(self):
        pages = [
            {
                "turn": 1,
                "phase": 0,
                "actor": "allies",
                "records": [
                    types.SimpleNamespace(
                        ar_ord=1,
                        ar_type="move",
                        unit_id=101,
                        route=["[10, 10]", "(11, 10)"],
                    )
                ],
            },
            {
                "turn": 1,
                "phase": 1,
                "actor": "axis",
                "records": [
                    types.SimpleNamespace(
                        ar_ord=2,
                        ar_type="move",
                        unit_id=24,
                        route=["[39, 31]", "[38, 32]", "[37, 32]"],
                    ),
                    types.SimpleNamespace(
                        ar_ord=3,
                        ar_type="combat",
                        att_id=228,
                        dfe_id=146,
                        location=[25, 28],
                        dfe_killed=1,
                        retreat_route=None,
                        straggler_moves=[{"unit_id": 146, "route": ["[25, 28]", "[26, 28]"]}],
                    ),
                ]
                + [
                    types.SimpleNamespace(
                        ar_ord=ordinal,
                        ar_type="move",
                        unit_id=24,
                        route=[[39, 31], [38, 32]],
                    )
                    for ordinal in range(4, 63)
                ],
            },
            {
                "turn": 2,
                "phase": 0,
                "actor": "allies",
                "records": [
                    types.SimpleNamespace(
                        ar_ord=63,
                        ar_type="move",
                        unit_id=101,
                        route=[[10, 10], [11, 10]],
                    )
                ],
            },
        ]

        class FinishedView(View):
            def is_game_finished(self):
                return True

        class FakeHistory:
            def __init__(self):
                self.index = len(pages) - 1
                self._load()

            def _load(self):
                page = pages[self.index]
                self._current_turn = page["turn"]
                self._current_phase = page["phase"]
                self.phasing_faction = page["actor"]
                self._ar_list = page["records"]

            def has_prev_turn(self):
                return self.index > 0

            def set_prev_turn(self):
                self.index -= 1
                self._load()

        fake = FakeHistory()
        app = types.SimpleNamespace(
            ctrl=types.SimpleNamespace(
                world_ctrl=types.SimpleNamespace(
                    game_proxy=types.SimpleNamespace(get_history_proxy=lambda: fake)
                )
            )
        )
        result = D["_history_from_view"](app, FinishedView(), limit=50)

        # The old 50-record default must not cut off the post-game timeline.
        self.assertEqual(result["mode"], "postgame_full_replay")
        self.assertFalse(result["fog_redacted"])
        self.assertTrue(result["complete"])
        self.assertEqual(result["source"], "native_history_proxy")
        self.assertEqual(result["returned"], 63)
        self.assertEqual(result["total_records"], 63)
        self.assertEqual([row["ordinal"] for row in result["records"]], list(range(1, 64)))
        self.assertEqual(result["turn_range"], {"first": 1, "last": 2})
        self.assertEqual(result["actor_counts"], {"allies": 2, "axis": 61})
        self.assertEqual(result["action_type_counts"], {"move": 62, "combat": 1})
        self.assertEqual(
            [(group["turn"], group["phase"], group["actor_faction"]) for group in result["groups"]],
            [(1, 0, "allies"), (1, 1, "axis"), (2, 0, "allies")],
        )
        self.assertEqual([group["record_count"] for group in result["groups"]], [1, 61, 1])
        self.assertTrue(all(row["visibility"] == "postgame_full" for row in result["records"]))
        self.assertNotIn("opponent_redacted", str(result["records"]))

        opponent_move = next(row for row in result["records"] if row["ordinal"] == 2)
        self.assertEqual(opponent_move["actor_faction"], "axis")
        self.assertEqual(opponent_move["record"]["unit_id"], 24)
        self.assertEqual(opponent_move["record"]["route"], [[39, 31], [38, 32], [37, 32]])
        opponent_combat = next(row for row in result["records"] if row["ordinal"] == 3)
        self.assertEqual(opponent_combat["actor_faction"], "axis")
        self.assertEqual(opponent_combat["record"]["att_id"], 228)
        self.assertEqual(opponent_combat["record"]["dfe_id"], 146)
        self.assertEqual(
            opponent_combat["record"]["straggler_moves"][0]["route"],
            [[25, 28], [26, 28]],
        )
        self.assertIn("Post-game complete action timeline for both sides", result["note"])

    def test_finished_history_fallback_also_reveals_all_rows(self):
        class FinishedView(View):
            def is_game_finished(self):
                return True

        view = FinishedView()
        view._game = types.SimpleNamespace(
            ar_list=[
                types.SimpleNamespace(ar_ord=4, ar_type="move", unit_id=1, route=["[1, 2]", "[1, 3]"]),
                types.SimpleNamespace(ar_ord=5, ar_type="combat", att_id=2, dfe_id=3, location=[1, 2]),
            ],
            get_unit=lambda uid: types.SimpleNamespace(faction="allies" if int(uid) == 1 else "axis"),
        )
        result = D["_history_from_view"](APP, view, limit=1)
        self.assertEqual(result["source"], "current_ar_list")
        self.assertEqual(result["mode"], "postgame_full_replay")
        self.assertTrue(result["complete"])
        self.assertEqual([row["ordinal"] for row in result["records"]], [4, 5])
        self.assertTrue(all(row["visibility"] == "postgame_full" for row in result["records"]))
        self.assertEqual(result["records"][0]["record"]["route"], [[1, 2], [1, 3]])
        self.assertEqual(result["records"][1]["record"]["att_id"], 2)
        self.assertIsNone(result["records"][1]["actor_faction"])
        self.assertNotIn("opponent_redacted", str(result["records"]))

    def test_finished_state_probe_fails_closed(self):
        self.assertFalse(D["_is_finished_view"](View()))
        self.assertFalse(
            D["_is_finished_view"](types.SimpleNamespace(is_game_finished=lambda: 1 / 0))
        )

        class FinishedView(View):
            def is_game_finished(self):
                return True

        self.assertTrue(D["_is_finished_view"](FinishedView()))


if __name__ == "__main__":
    unittest.main()
