"""Regression coverage for semantically equivalent native AP spent codes."""

from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
TESTS_DIR = Path(__file__).resolve().parent
if str(TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR))

import test_turn_awareness as T  # noqa: E402
import test_review_v040 as R  # noqa: E402
from uoc2_mcp.planner import DEFAULT_STOP_ON, evaluate_stop_conditions  # noqa: E402


D = T.D
APP = T.APP


class ApStateRegressionTests(unittest.TestCase):
    def test_native_ap_enum_collapses_to_three_manual_states(self):
        # Native constants: ap_none=0, ap_conv=1, ap_lock=2, ap_full=3.
        self.assertEqual(D["_ap_state_label"](0), "expended")
        self.assertEqual(D["_ap_state_label"](1), "expended")
        self.assertEqual(D["_ap_state_label"](2), "locked")
        self.assertEqual(D["_ap_state_label"](3), "available")
        self.assertEqual(D["_ap_native_state_label"](0), "spent_or_unavailable")
        self.assertEqual(D["_ap_native_state_label"](1), "conversion")
        self.assertIsNone(D["_ap_state_label"](None))

    def test_extended_only_preview_and_actual_conversion_do_not_false_alarm(self):
        view = R.MoveView()
        # US 90th in the incident: 3 normal MPs, one extended MP, AP available.
        view.unit.mp, view.unit.ap, view.unit.xmove = 3, 3, 1

        def route_to_data(unit_id, route, ext):
            if ext:
                # Native route_to_data reports ap_none(0) for the spent route.
                return types.SimpleNamespace(route=route, mp=0, ap=0, undoable=True, combats=[])
            return types.SimpleNamespace(route=route, mp=1, ap=1, undoable=False, combats=[])

        view.route_to_data = route_to_data
        with patch.dict(D, {"_require_agent_turn": lambda app, seat: (object(), view)}):
            preview = D["preview_action"](
                APP, "axis", {"kind": "move", "unit_id": 1, "to": [3, 2], "ext": True}
            )
        self.assertEqual(preview["mp_after"], 0)
        self.assertEqual(preview["action_points_before"], 3)
        self.assertEqual(preview["action_points_before_state"], "available")
        self.assertEqual(preview["action_points_after"], 0)
        self.assertEqual(preview["action_points_after_state"], "expended")
        self.assertEqual(preview["action_points_after_native_state"], "spent_or_unavailable")
        self.assertFalse(preview["attack_forecast_available_after_move"])

        class Ctrl:
            def __init__(self):
                self.game_proxy = self

            def action_move(self, unit_id, route):
                view.unit.uv = tuple(route[-1])
                # Native Move._move_traverse records the AP expenditure as
                # ap_conv(1), not route_to_data's coarse ap_none(0).
                view.unit.mp, view.unit.ap = 0, 1
                view._game.ar_ord = 6
                return types.SimpleNamespace(
                    ar_type="move",
                    unit_id=unit_id,
                    route=[list(point) for point in route],
                    ar_ord=6,
                )

            def play_game_action(self, action_func, *args, **kwargs):
                return action_func(*args, **kwargs), types.SimpleNamespace(events={})

        ctrl = Ctrl()
        replacements = {
            "_require_agent_turn": lambda app, seat: (ctrl, view),
            "_view": lambda proxy, seat: view,
            "_world": lambda app: ctrl,
        }
        with patch.dict(D, replacements):
            result = D["execute_action"](
                APP,
                "axis",
                {"kind": "move", "unit_id": 1, "to": [3, 2], "ext": True},
                "1:0:5",
                detail="full",
            )
        outcome = result["move_outcome"]
        self.assertEqual(outcome["planned_mp_after"], outcome["observed_mp_after"])
        self.assertEqual(outcome["planned_action_points_after"], 0)
        self.assertEqual(outcome["observed_action_points_after"], 1)
        self.assertEqual(outcome["planned_action_points_after_state"], "expended")
        self.assertEqual(outcome["observed_action_points_after_state"], "expended")
        self.assertEqual(outcome["planned_action_points_after_native_state"], "spent_or_unavailable")
        self.assertEqual(outcome["observed_action_points_after_native_state"], "conversion")
        self.assertFalse(outcome["action_points_raw_codes_match"])
        self.assertTrue(outcome["action_points_match_plan"])
        self.assertEqual(outcome["action_points_comparison"], "manual_state_not_raw_enum_code")
        self.assertIn("not counts", outcome["action_points_note"])
        self.assertNotIn(
            "unexpected_action_points",
            evaluate_stop_conditions(result, DEFAULT_STOP_ON, "axis"),
        )
        # The raw native transition remains visible, now with its meaning.
        changed = {tuple(item["changes"]["uv"]["to"]): item for item in result["changed_units"]}[ (3, 2) ]
        self.assertEqual(changed["changes"]["action_points"], {"from": 3, "to": 1})
        self.assertEqual(
            changed["changes"]["action_points_state"],
            {"from": "available", "to": "expended"},
        )

    def test_real_locked_vs_available_discrepancy_still_triggers(self):
        # Existing v0.4 integration scenario: predicted locked(2), observed
        # available(3) is a real manual-state difference and must still stop.
        view = R.MoveView()
        class Ctrl:
            def __init__(self):
                self.game_proxy = self

            def action_move(self, unit_id, route):
                view.unit.uv = (2, 2)
                view.unit.mp, view.unit.ap = 0, 3
                view._game.ar_ord = 6
                return types.SimpleNamespace(
                    ar_type="move",
                    unit_id=unit_id,
                    route=[[1, 1], [2, 2]],
                    ar_ord=6,
                )

            def play_game_action(self, action_func, *args, **kwargs):
                return action_func(*args, **kwargs), types.SimpleNamespace(events={})

        ctrl = Ctrl()
        replacements = {
            "_require_agent_turn": lambda app, seat: (ctrl, view),
            "_view": lambda proxy, seat: view,
            "_world": lambda app: ctrl,
        }
        with patch.dict(D, replacements):
            result = D["execute_action"](
                APP,
                "axis",
                {"kind": "move", "unit_id": 1, "to": [3, 2], "ext": True},
                "1:0:5",
                detail="full",
            )
        outcome = result["move_outcome"]
        self.assertEqual(outcome["planned_action_points_after_state"], "locked")
        self.assertEqual(outcome["observed_action_points_after_state"], "available")
        self.assertFalse(outcome["action_points_match_plan"])
        self.assertIn(
            "unexpected_action_points",
            evaluate_stop_conditions(result, DEFAULT_STOP_ON, "axis"),
        )


if __name__ == "__main__":
    unittest.main()
