"""Regression tests for the v0.5.0 audit findings fixed in v0.5.1."""

from __future__ import annotations

import copy
import json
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
from uoc2_mcp import __version__  # noqa: E402
from uoc2_mcp.server import MCPServer  # noqa: E402
from uoc2_mcp.session import BridgeError, EXPECTED_BRIDGE_VERSION  # noqa: E402


D = T.D
APP = T.APP
BRIDGE = T.BRIDGE


def app_for_game(game):
    return types.SimpleNamespace(
        locale=APP.locale,
        ctrl=types.SimpleNamespace(
            world_ctrl=types.SimpleNamespace(
                game_proxy=types.SimpleNamespace(_game=game)
            )
        ),
    )


class PlanGame:
    """Small bridge double that revokes IDs as soon as its revision advances."""

    def __init__(self):
        self.revision = "1:0:5"
        self.calls: list[tuple[str, dict]] = []

    def rpc(self, method, params=None, **kwargs):
        params = copy.deepcopy(params or {})
        self.calls.append((method, params))
        if method == "resolve_plan_actions":
            self.assert_preflight(params)
            return {
                "revision": self.revision,
                "actions": [
                    {"kind": "move", "unit_id": 1, "to": [2, 1], "ext": True},
                    {"kind": "move", "unit_id": 2, "to": [3, 1], "ext": False},
                ],
                "resolved_option_count": 2,
            }
        if method == "execute_action":
            if params.get("detail") != "full":
                raise BridgeError(
                    "audit_regression",
                    "plan guards need the full native receipt internally",
                )
            action = params["action"]
            if "option_id" in action:
                raise BridgeError(
                    "option_expired",
                    "an option from the starting revision cannot be submitted after step 1",
                    {"step_revision": self.revision},
                )
            if params.get("expected_revision") != self.revision:
                raise BridgeError(
                    "revision_conflict",
                    "the server must chain the revision returned by the previous step",
                    {"expected_revision": params.get("expected_revision"), "current_revision": self.revision},
                )
            previous = self.revision
            self.revision = "1:0:6" if previous == "1:0:5" else "1:0:7"
            return {
                "result": {
                    "action_type": "move",
                    "action_record": {
                        "ar_type": "move",
                        "unit_id": action["unit_id"],
                        "native_secret_blob": "NATIVE-RECORD-MUST-STAY-INTERNAL",
                    },
                    "changed_units": [],
                    "changed_headquarters": [],
                    "summary": f"unit {action['unit_id']} moved",
                    "state_revision": self.revision,
                },
                "status": {
                    "can_act": True,
                    "phase": "agent_turn",
                    "finished": False,
                    "animating": False,
                },
                "revision": self.revision,
                "event_cursor": 8 if previous == "1:0:5" else 9,
            }
        raise AssertionError(f"unexpected RPC {method}")

    def assert_preflight(self, params):
        assert params["plan_key"] == "multi-step"
        assert params["expected_revision"] == "1:0:5"
        assert [step.get("option_id") for step in params["steps"]] == [
            "o_from_initial_snapshot",
            "o_also_from_initial_snapshot",
        ]


class PlanCrossModuleTests(unittest.TestCase):
    def setUp(self):
        D["_OPTION_REGISTRY"].clear()
        D["_OPTION_KEY_INDEX"].clear()
        BRIDGE._PLAN_RESOLUTIONS.clear()

    def tearDown(self):
        BRIDGE._PLAN_RESOLUTIONS.clear()

    def test_domain_preflights_all_option_ids_together_at_starting_revision(self):
        view = R.MoveView()
        options = D["_unit_options"](APP, view, view.unit)
        refs = [{"option_id": move["option_id"]} for move in options["moves"][:2]]
        steps = [refs[0], {"kind": "move", "unit_id": 99, "to": [1, 1], "ext": False}, refs[1]]
        with patch.dict(D, {"_require_agent_turn": lambda app, seat: (object(), view)}):
            preflight = D["resolve_plan_actions"](APP, "axis", steps, "1:0:5")
        self.assertEqual(preflight["revision"], "1:0:5")
        self.assertEqual(preflight["resolved_option_count"], 2)
        self.assertEqual(len(preflight["actions"]), 3)
        self.assertEqual(preflight["actions"][1], steps[1])
        self.assertNotIn("option_id", preflight["actions"][0])
        self.assertNotIn("option_id", preflight["actions"][2])
        self.assertEqual({action["kind"] for action in preflight["actions"]}, {"move"})

        # No action ran during preflight.  Once the board changes, the original
        # pair is expired as a unit; a bad later handle reports its step before
        # the first action could run.
        self.assertEqual(view._game.ar_ord, 5)
        view._game.ar_ord = 6
        with patch.dict(D, {"_require_agent_turn": lambda app, seat: (object(), view)}):
            with self.assertRaises(D["DomainError"]) as caught:
                D["resolve_plan_actions"](
                    APP,
                    "axis",
                    [{"kind": "move", "unit_id": 1, "to": [2, 1], "ext": False}, refs[0]],
                    "1:0:6",
                )
        self.assertEqual(caught.exception.code, "option_expired")
        self.assertEqual(caught.exception.details["step"], 1)
        self.assertTrue(caught.exception.details["plan_preflight"])
        self.assertEqual(caught.exception.details["actions_executed"], 0)

    def test_bridge_memoizes_one_plan_resolution_for_idempotent_retry(self):
        seen = []
        app = app_for_game(object())

        def resolve_plan_actions(app_arg, seat, steps, expected_revision=None):
            seen.append((app_arg, seat, copy.deepcopy(steps), expected_revision))
            return {
                "revision": expected_revision,
                "actions": [{"kind": "move", "unit_id": 1, "to": [2, 1], "ext": True}],
                "resolved_option_count": 1,
            }

        domain = types.SimpleNamespace(
            resolve_plan_actions=resolve_plan_actions,
            DomainError=D["DomainError"],
        )
        params = {
            "seat": "axis",
            "steps": [{"option_id": "o_initial"}],
            "plan_key": "cached-plan",
            "expected_revision": "1:0:5",
        }
        with patch.object(BRIDGE, "_game_app", return_value=app), patch.object(
            BRIDGE, "_domain", return_value=domain
        ):
            first = BRIDGE._dispatch("resolve_plan_actions", params)
            second = BRIDGE._dispatch("resolve_plan_actions", copy.deepcopy(params))
            with self.assertRaises(D["DomainError"]) as caught:
                BRIDGE._dispatch(
                    "resolve_plan_actions",
                    {**params, "steps": [{"option_id": "o_a_different_action"}]},
                )
        self.assertEqual(len(seen), 1)
        self.assertEqual(first["actions"], second["actions"])
        self.assertTrue(second["replayed"])
        self.assertNotIn("replayed", first)
        self.assertEqual(caught.exception.code, "idempotency_key_conflict")

    def test_plan_resolves_two_ids_once_then_executes_plain_revalidated_steps(self):
        server = MCPServer("axis", auto_launch=False, observe=False)
        game = PlanGame()
        server.game = game
        response = server.call_tool(
            "uoc2_execute_plan",
            {
                "steps": [
                    {"option_id": "o_from_initial_snapshot"},
                    {"option_id": "o_also_from_initial_snapshot"},
                ],
                "plan_key": "multi-step",
                "expected_revision": "1:0:5",
            },
        )["structuredContent"]
        self.assertTrue(response["ok"])
        result = response["data"]
        self.assertTrue(result["completed"])
        self.assertEqual(result["executed_count"], 2)
        self.assertEqual(result["next_step_index"], 2)
        self.assertEqual(result["option_ids_resolved"], 2)
        self.assertEqual([call[0] for call in game.calls], [
            "resolve_plan_actions", "execute_action", "execute_action",
        ])
        action_calls = [params for method, params in game.calls if method == "execute_action"]
        self.assertEqual([params["detail"] for params in action_calls], ["full", "full"])
        self.assertTrue(all("option_id" not in params["action"] for params in action_calls))
        self.assertEqual(
            [params["action"]["to"] for params in action_calls], [[2, 1], [3, 1]]
        )
        self.assertEqual(
            [params["expected_revision"] for params in action_calls], ["1:0:5", "1:0:6"]
        )
        self.assertEqual(
            [params["idempotency_key"] for params in action_calls],
            ["multi-step:0", "multi-step:1"],
        )
        public = json.dumps(result, ensure_ascii=False)
        self.assertNotIn("action_record", public)
        self.assertNotIn("NATIVE-RECORD-MUST-STAY-INTERNAL", public)
        self.assertEqual(len(result["steps"]), 2)

    def test_plan_preflight_error_executes_nothing_even_with_a_valid_first_step(self):
        class Game:
            def __init__(self):
                self.calls = []

            def rpc(self, method, params=None, **kwargs):
                self.calls.append((method, copy.deepcopy(params)))
                if method == "resolve_plan_actions":
                    raise BridgeError(
                        "option_expired",
                        "the later handle belongs to an old board",
                        {
                            "option_id": "o_late",
                            "step": 1,
                            "plan_preflight": True,
                            "actions_executed": 0,
                        },
                    )
                raise AssertionError("no native action may run before all IDs resolve")

        server = MCPServer("axis", auto_launch=False, observe=False)
        game = Game()
        server.game = game
        result = server.call_tool(
            "uoc2_execute_plan",
            {
                "steps": [
                    {"kind": "move", "unit_id": 1, "to": [2, 1], "ext": True},
                    {"option_id": "o_late"},
                ],
                "plan_key": "bad-late-id",
            },
        )["structuredContent"]["data"]
        self.assertEqual(result["executed_count"], 0)
        self.assertEqual(result["next_step_index"], 0)
        self.assertFalse(result["completed"])
        self.assertEqual(result["stopped_reason"], "action_error")
        self.assertEqual(result["stopped_detail"]["step"], 1)
        self.assertEqual(result["stopped_detail"]["code"], "option_expired")
        self.assertEqual(result["stopped_detail"]["during"], "option_preflight_resolution")
        self.assertEqual(result["stopped_detail"]["actions_executed"], 0)
        self.assertEqual([method for method, _params in game.calls], ["resolve_plan_actions"])

    def _guard_plan(self, result, stop_on):
        class Game:
            def __init__(self):
                self.calls = []

            def rpc(self, method, params=None, **kwargs):
                self.calls.append((method, copy.deepcopy(params)))
                if method != "execute_action":
                    raise AssertionError(f"unexpected RPC {method}")
                return {
                    "result": copy.deepcopy(result),
                    "status": {
                        "can_act": True,
                        "phase": "agent_turn",
                        "finished": False,
                        "animating": False,
                    },
                    "revision": result["state_revision"],
                }

        server = MCPServer("axis", auto_launch=False, observe=False)
        game = Game()
        server.game = game
        plan = server.call_tool(
            "uoc2_execute_plan",
            {
                "steps": [{"kind": "move"}, {"kind": "move"}],
                "plan_key": "guard-full-" + "-".join(stop_on),
                "stop_on": stop_on,
            },
        )["structuredContent"]["data"]
        return plan, game

    def test_default_objective_guard_uses_full_record_and_stops_remainder(self):
        result = {
            "action_type": "move",
            "action_record": {
                "ar_type": "move",
                "captured_objectives": [3],
                "native_secret_blob": "OBJECTIVE-RECORD-MUST-NOT-LEAK",
            },
            "changed_units": [],
            "changed_headquarters": [],
            "state_revision": "1:0:6",
            "summary": "Objective captured.",
        }
        plan, game = self._guard_plan(result, [])
        # An explicitly empty list disables guards; exercise the real default
        # (omitted argument) in a second call.
        self.assertEqual(plan["executed_count"], 2)
        self.assertEqual(game.calls[0][1]["detail"], "full")

        class DefaultGuardGame:
            def __init__(self):
                self.calls = []

            def rpc(self, method, params=None, **kwargs):
                self.calls.append((method, copy.deepcopy(params)))
                return {
                    "result": copy.deepcopy(result),
                    "status": {"can_act": True, "phase": "agent_turn", "finished": False},
                    "revision": "1:0:6",
                }

        server = MCPServer("axis", auto_launch=False, observe=False)
        game2 = DefaultGuardGame()
        server.game = game2
        plan = server.call_tool(
            "uoc2_execute_plan",
            {
                "steps": [{"kind": "move"}, {"kind": "move"}],
                "plan_key": "objective-default-guard",
            },
        )["structuredContent"]["data"]
        self.assertEqual(plan["executed_count"], 1)
        self.assertFalse(plan["completed"])
        self.assertEqual(plan["stopped_reason"], "stop_condition")
        self.assertEqual(plan["stopped_detail"]["conditions"], ["objective_change"])
        self.assertEqual(len(game2.calls), 1)
        self.assertEqual(game2.calls[0][1]["detail"], "full")
        public = json.dumps(plan, ensure_ascii=False)
        self.assertNotIn("action_record", public)
        self.assertNotIn("OBJECTIVE-RECORD-MUST-NOT-LEAK", public)

    def test_friendly_step_loss_guard_is_independent_of_combat_guard(self):
        result = {
            "action_type": "combat",
            "action_record": {"ar_type": "combat", "att_killed": 1, "att_suppressed": 0},
            "changed_units": [{"id": 1, "faction": "axis", "changes": {"steps": {"from": 3, "to": 2}}}],
            "changed_headquarters": [],
            "state_revision": "1:0:6",
            "summary": "A permanent friendly step was lost.",
        }
        plan, game = self._guard_plan(result, ["friendly_step_loss"])
        self.assertEqual(plan["executed_count"], 1)
        self.assertEqual(plan["stopped_reason"], "stop_condition")
        self.assertEqual(plan["stopped_detail"]["conditions"], ["friendly_step_loss"])
        self.assertEqual(len(game.calls), 1)
        self.assertEqual(game.calls[0][1]["detail"], "full")

    def test_missing_native_record_stops_with_guard_error_instead_of_continuing(self):
        result = {
            "action_type": "move",
            "changed_units": [],
            "changed_headquarters": [],
            "state_revision": "1:0:6",
            "summary": "A malformed/legacy summary without action_record.",
        }
        plan, game = self._guard_plan(result, ["objective_change"])
        self.assertEqual(plan["executed_count"], 1)
        self.assertFalse(plan["completed"])
        self.assertEqual(plan["stopped_reason"], "guard_error")
        self.assertIn("full action_record", plan["steps"][0]["guard_error"])
        self.assertEqual(len(game.calls), 1)


class PrivacyRegressionTests(unittest.TestCase):
    def test_same_visible_prefix_hides_suffix_length_in_helper_and_receipt(self):
        # Native get_viewer_fow_method returns True for obscured hexes.
        visible = lambda uv: uv[0] > 2  # noqa: E731
        one_hidden = [[1, 1], [2, 1], [3, 1], [4, 1]]
        three_hidden = [[1, 1], [2, 1], [3, 1], [4, 1], [5, 1], [6, 1]]
        short_route, short_meta = D["_fog_safe_retreat_route"](one_hidden, visible)
        long_route, long_meta = D["_fog_safe_retreat_route"](three_hidden, visible)
        self.assertEqual(short_route, [[1, 1], [2, 1], [3, 1]])
        self.assertEqual(short_route, long_route)
        self.assertEqual(short_meta, long_meta)
        self.assertEqual(short_meta, {
            "retreat_route_redacted": True,
            "retreat_route_visibility": "native_prefix_through_first_obscured_tile",
        })
        self.assertNotIn("retreat_route_hidden_steps", short_meta)
        self.assertNotIn("retreat_route_hidden_steps", long_meta)

        raw_short = {"retreat_route": one_hidden, "retreat_route_hidden_steps": 1}
        raw_long = {"retreat_route": three_hidden, "retreat_route_hidden_steps": 3}
        with patch.dict(D, {"_viewer_fow_predicate": lambda view: visible}):
            D["_redact_live_retreat_route"](raw_short, object())
            D["_redact_live_retreat_route"](raw_long, object())
        self.assertEqual(raw_short, raw_long)
        self.assertNotIn("retreat_route_hidden_steps", raw_short)
        self.assertEqual(raw_short["retreat_route"], short_route)

    def test_live_history_removes_any_hidden_step_count_field(self):
        record = types.SimpleNamespace(
            ar_ord=1,
            ar_type="combat",
            retreat_route=[[1, 1], [2, 1], [3, 1]],
            retreat_route_hidden_steps=2,
        )
        live = D["_public_history_record"](record, own=True, turn=1, phase=0)
        self.assertNotIn("retreat_route_hidden_steps", live["record"])


class ImmutableSituationTests(unittest.TestCase):
    def setUp(self):
        D["_SITUATION_BASELINES"].clear()
        D["_SITUATION_EXPIRED"].clear()
        self.view = R.FieldAccuracyTests().enriched_view()
        self.world = types.SimpleNamespace(game_proxy=types.SimpleNamespace(_game=self.view._game))
        self.ctrl = types.SimpleNamespace(world_ctrl=self.world)
        self.app = types.SimpleNamespace(locale=APP.locale, ctrl=self.ctrl)
        self.replacements = {
            "_require_agent_turn": lambda app, seat, allow_finished=False: (self.world, self.view),
            "get_status": lambda app, seat: {"phase": "agent_turn", "can_act": True, "finished": False},
        }

    def tearDown(self):
        D["_SITUATION_BASELINES"].clear()
        D["_SITUATION_EXPIRED"].clear()

    def read(self, **kwargs):
        with patch.dict(D, self.replacements):
            return D["get_situation"](self.app, "allies", **kwargs)

    def test_same_revision_notice_change_gets_new_content_token_and_preserves_old_base(self):
        notices = {
            "value": {
                "available": True,
                "source": "test MessageCtrl",
                "count": 1,
                "items": [{"text": "First notice", "msg_type": 0, "msg_id": 1}],
            }
        }
        with patch.dict(D, {"_native_ui_messages": lambda app: copy.deepcopy(notices["value"])}):
            first = self.read()
            first_token = first["view_token"]
            first_base = D["_SITUATION_BASELINES"][first_token]["result"]
            self.assertEqual(first_base["ui_messages"]["items"][0]["text"], "First notice")
            self.assertNotIn("view_token", first_base)

            # Mutating the response object cannot mutate the stored baseline.
            first["ui_messages"]["items"][0]["text"] = "caller changed this"
            self.assertEqual(
                D["_SITUATION_BASELINES"][first_token]["result"]["ui_messages"]["items"][0]["text"],
                "First notice",
            )

            notices["value"] = {
                "available": True,
                "source": "test MessageCtrl",
                "count": 2,
                "items": [
                    {"text": "First notice", "msg_type": 0, "msg_id": 1},
                    {"text": "Second notice", "msg_type": 0, "msg_id": 2},
                ],
            }
            # This is the reported sequence: the first delta against the old
            # token is correct, but a retry of that same token used to become
            # "unchanged" because the old snapshot had been overwritten.
            delta = self.read(delta=True, since_view_token=first_token)
            second_token = delta["view_token"]
            self.assertEqual(delta["revision"], first["revision"])
            self.assertNotEqual(second_token, first_token)
            self.assertTrue(delta["delta"]["applied"])
            self.assertTrue(delta["delta"]["changed"])
            self.assertIn("ui_messages", delta["delta"]["changes"])
            self.assertEqual(delta["delta"]["changes"]["ui_messages"]["count"], 2)
            self.assertEqual(len(D["_SITUATION_BASELINES"]), 2)
            self.assertEqual(
                D["_SITUATION_BASELINES"][first_token]["result"]["ui_messages"]["items"][0]["text"],
                "First notice",
            )
            self.assertEqual(
                D["_SITUATION_BASELINES"][first_token]["result"]["ui_messages"]["count"], 1
            )
            self.assertEqual(
                D["_SITUATION_BASELINES"][second_token]["result"]["ui_messages"]["count"], 2
            )

            # Retrying with the same old token must repeat the change, not say
            # "no change" after overwriting the old snapshot at the same revision.
            retry = self.read(delta=True, since_view_token=first_token)
            self.assertTrue(retry["delta"]["applied"])
            self.assertTrue(retry["delta"]["changed"])
            self.assertIn("ui_messages", retry["delta"]["changes"])
            self.assertEqual(retry["delta"]["changes"]["ui_messages"]["count"], 2)
            self.assertEqual(retry["view_token"], second_token)
            self.assertEqual(
                D["_SITUATION_BASELINES"][first_token]["result"]["ui_messages"]["count"], 1
            )
            self.assertEqual(
                D["_SITUATION_BASELINES"][second_token]["result"]["ui_messages"]["count"], 2
            )
            # A full read of the same current content reuses its immutable slot.
            full_again = self.read()
            self.assertEqual(full_again["view_token"], second_token)
            self.assertEqual(len(D["_SITUATION_BASELINES"]), 2)


class VersionGateTests(unittest.TestCase):
    def test_server_package_version_and_compatible_bridge_gate_are_consistent(self):
        self.assertEqual(__version__, "0.7.0")
        self.assertEqual(EXPECTED_BRIDGE_VERSION, __version__)
        self.assertEqual(BRIDGE.BRIDGE_VERSION, EXPECTED_BRIDGE_VERSION)
        package = json.loads((ROOT / "dsh-bundle" / "package.json").read_text(encoding="utf-8"))
        self.assertEqual(package["version"], __version__)


if __name__ == "__main__":
    unittest.main()
