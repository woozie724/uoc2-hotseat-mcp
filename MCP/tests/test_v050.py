"""Regression tests for v0.5.0 option handles, slim receipts and incremental views."""

from __future__ import annotations

import copy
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
from uoc2_mcp.planner import DEFAULT_STOP_ON, evaluate_stop_conditions, summarize_plan_step  # noqa: E402
from uoc2_mcp.server import ACTION_SCHEMA, MCPServer, TOOLS  # noqa: E402


D = T.D
BRIDGE = T.BRIDGE
APP = T.APP


def app_for_game(game):
    return types.SimpleNamespace(
        locale=APP.locale,
        ctrl=types.SimpleNamespace(
            world_ctrl=types.SimpleNamespace(
                game_proxy=types.SimpleNamespace(_game=game)
            )
        ),
    )


class V050Base(unittest.TestCase):
    def setUp(self):
        D["_OPTION_REGISTRY"].clear()
        D["_OPTION_KEY_INDEX"].clear()
        D["_RECEIPT_REGISTRY"].clear()
        D["_RECEIPT_EXPIRED"].clear()
        D["_SITUATION_BASELINES"].clear()
        D["_SITUATION_EXPIRED"].clear()
        self.app = app_for_game(R.MoveView()._game)

    def tearDown(self):
        D["_OPTION_REGISTRY"].clear()
        D["_OPTION_KEY_INDEX"].clear()
        D["_RECEIPT_REGISTRY"].clear()
        D["_RECEIPT_EXPIRED"].clear()
        D["_SITUATION_BASELINES"].clear()
        D["_SITUATION_EXPIRED"].clear()


class OptionHandleTests(V050Base):
    def test_unit_options_issue_deterministic_bound_opaque_ids_across_reads(self):
        view = R.MoveView()
        first = D["_unit_options"](APP, view, view.unit)
        second = D["_unit_options"](APP, view, view.unit)
        ids_first = [move["option_id"] for move in first["moves"]]
        ids_second = [move["option_id"] for move in second["moves"]]
        self.assertEqual(ids_first, ids_second)
        self.assertTrue(all(value.startswith("o") and value[1:].isdigit() and len(value) == 10 for value in ids_first))
        self.assertEqual(len(ids_first), len(set(ids_first)))
        self.assertNotIn("kind", ids_first[0])
        extended = next(m for m in first["moves"] if m["to"] == [3, 2] and m["ext"] is True)
        normal = next(m for m in first["moves"] if m["to"] == [3, 2] and m["ext"] is False)
        self.assertNotEqual(extended["option_id"], normal["option_id"])
        entry = D["_OPTION_REGISTRY"][extended["option_id"]]
        self.assertEqual(entry["seat"], "axis")
        self.assertEqual(entry["revision"], "1:0:5")
        self.assertEqual(entry["action"], {"kind": "move", "unit_id": 1, "to": [3, 2], "ext": True})

    def test_option_id_alone_previews_and_canonical_executes_with_conflict_checks(self):
        view = R.MoveView()
        options = D["_unit_options"](APP, view, view.unit)
        move = next(m for m in options["moves"] if m["to"] == [3, 2] and m["ext"] is False)
        option_id = move["option_id"]
        with patch.dict(D, {"_require_agent_turn": lambda app, seat: (object(), view)}):
            preview = D["preview_action"](APP, "axis", {"option_id": option_id})
            self.assertTrue(preview["legal"])
            self.assertEqual(preview["route"], [[1, 1], [2, 1], [3, 2]])
            self.assertEqual(preview["route_mode"], "normal")
            with self.assertRaises(D["DomainError"]) as caught:
                D["preview_action"](
                    APP, "axis", {"option_id": option_id, "kind": "move", "to": [2, 1], "ext": False}
                )
            self.assertEqual(caught.exception.code, "option_payload_conflict")
            with self.assertRaises(D["DomainError"]) as caught:
                D["preview_action"](APP, "allies", {"option_id": option_id})
            self.assertEqual(caught.exception.code, "option_context_mismatch")

        class Ctrl:
            def __init__(self):
                self.game_proxy = self
                self.view = view
                self.calls = []

            def action_move(self, uid, route):
                self.calls.append((uid, copy.deepcopy(route)))
                view.unit.uv = tuple(route[-1])
                view.unit.mp, view.unit.ap = 1, 1
                view._game.ar_ord = 6
                return types.SimpleNamespace(
                    ar_type="move", unit_id=uid, route=[list(point) for point in route], ar_ord=6
                )

            def play_game_action(self, action_func, *args, **kwargs):
                return action_func(*args, **kwargs), types.SimpleNamespace(events={})

        ctrl = Ctrl()
        app = app_for_game(view._game)
        replacements = {
            "_require_agent_turn": lambda app, seat: (ctrl, view),
            "_view": lambda proxy, seat: view,
        }
        with patch.dict(D, replacements):
            slim = D["execute_action"](app, "axis", {"option_id": option_id}, "1:0:5")
        # The handle resolved to the normal-mode route, not the extended route ending at the same hex.
        self.assertEqual(ctrl.calls, [(1, [(1, 1), (2, 1), (3, 2)])])
        self.assertEqual(slim["detail"], "summary")
        self.assertTrue(slim["receipt_id"].startswith("rcpt_"))
        # The old snapshot handle is now expired because the action moved the revision.
        with patch.dict(D, {"_require_agent_turn": lambda app, seat: (object(), view)}):
            with self.assertRaises(D["DomainError"]) as caught:
                D["preview_action"](APP, "axis", {"option_id": option_id})
        self.assertEqual(caught.exception.code, "option_expired")
        self.assertEqual(caught.exception.details["issued_revision"], "1:0:5")
        self.assertEqual(caught.exception.details["current_revision"], "1:0:6")

    def test_option_registry_eviction_and_new_game_context_fail_closed(self):
        view = R.MoveView()
        sample = {"kind": "air_attack", "target_id": 77, "odds": {"description": "ignored"}}
        with patch.dict(D, {"_OPTION_REGISTRY_LIMIT": 2}):
            first = D["_issue_option_id"](view, "axis", dict(sample))
            second = D["_issue_option_id"](view, "axis", {**sample, "target_id": 78})
            third = D["_issue_option_id"](view, "axis", {**sample, "target_id": 79})
        self.assertEqual(len(D["_OPTION_REGISTRY"]), 2)
        with patch.dict(D, {"_require_agent_turn": lambda app, seat: (object(), view)}):
            with self.assertRaises(D["DomainError"]) as caught:
                D["preview_action"](APP, "axis", {"option_id": first})
        self.assertEqual(caught.exception.code, "option_not_found")
        self.assertIn(third, D["_OPTION_REGISTRY"])
        self.assertNotEqual(second, third)
        # A different game object can keep the old ID text, but it cannot resolve it.
        old_game = view._game
        view._game = types.SimpleNamespace(ar_ord=5, route_to_data=view.route_to_data)
        try:
            with patch.dict(D, {"_require_agent_turn": lambda app, seat: (object(), view)}):
                with self.assertRaises(D["DomainError"]) as caught:
                    D["preview_action"](APP, "axis", {"option_id": third})
            self.assertEqual(caught.exception.code, "option_context_mismatch")
        finally:
            view._game = old_game

    def test_hq_and_strategic_listings_attach_bound_ids_to_public_options(self):
        hq = types.SimpleNamespace(id=21, faction="allies", branches={}, branch_levels={})
        view = types.SimpleNamespace(
            view_faction="allies", get_hq=lambda hid: hq, turn=1, phase=0,
            _game=types.SimpleNamespace(ar_ord=1),
        )
        ctrl = types.SimpleNamespace(game_proxy=types.SimpleNamespace(undo_possible=lambda: False))
        internal = [{
            "public": {"kind": "entrenchment", "hq_id": 21, "unit_id": 1, "cp_cost": 1, "action_variant": "x"},
            "fn_name": "action_entrenchment", "args": (21, 1),
        }]
        replacements = {
            "_require_agent_turn": lambda app, seat: (ctrl, view),
            "_hq_internal_options": lambda view, hid, **kwargs: (copy.deepcopy(internal), []),
            "_hq_summary": lambda app, view, hq: {"id": 21},
        }
        with patch.dict(D, replacements):
            hq_page = D["get_hq_options"](APP, "allies", 21)
        option_id = hq_page["options"][0]["option_id"]
        self.assertTrue(option_id.startswith("o") and option_id[1:].isdigit())
        self.assertEqual(D["_OPTION_REGISTRY"][option_id]["action"], {
            "kind": "entrenchment", "hq_id": 21, "unit_id": 1,
        })
        # Descriptive UI fields (cp_cost, action_variant) do not change the handle.
        variant = dict(hq_page["options"][0])
        variant.pop("option_id")
        variant["cp_cost"] = 999
        self.assertEqual(D["_issue_option_id"](view, "allies", variant), option_id)

        context = {key: [] for key in (
            "theater_assets cards_in_hand card_store prepositioned_assets enroute_hqs enroute_units "
            "enemy_enroute_hqs enemy_enroute_units logistics pending_cards hq_upgrades"
        ).split()}
        special = [{
            "group": "theater_assets",
            "public": {"kind": "air_attack", "target_id": 77, "target_name": "unit-77", "odds": {"raw": 1}},
        }]
        replacements.update({
            "_special_internal_options": lambda app, view: (special, [], context),
            "_direct_hqs": lambda view: [],
            "_supply_network_snapshot": lambda view: {},
        })
        with patch.dict(D, replacements):
            strategic = D["get_strategic_options"](APP, "allies")
        listed = strategic["options"]["theater_assets"][0]
        self.assertTrue(listed["option_id"].startswith("o") and listed["option_id"][1:].isdigit())
        self.assertEqual(D["_OPTION_REGISTRY"][listed["option_id"]]["action"], {
            "kind": "air_attack", "target_id": 77,
        })

    def test_guidance_actions_and_server_plan_accept_option_ids(self):
        view = R.MoveView()
        with patch.dict(D, {"_require_agent_turn": lambda app, seat: (object(), view)}):
            guidance = D["unit_guidance"](APP, "axis", 1, limit=20)
        self.assertTrue(guidance["moves"])
        self.assertTrue(all("option_id" in item["action"] for item in guidance["moves"]))
        for item in guidance["moves"]:
            self.assertNotIn("odds", item["action"])
            self.assertIn(item["action"]["ext"], (True, False))
        self.assertEqual(
            ACTION_SCHEMA["properties"]["option_id"]["type"], "string"
        )
        self.assertIn({"required": ["option_id"]}, ACTION_SCHEMA["anyOf"])
        tools = {tool["name"]: tool for tool in TOOLS}
        self.assertIn("uoc2_get_action_detail", tools)
        self.assertEqual(tools["uoc2_execute_action"]["inputSchema"]["properties"]["detail"]["default"], "summary")

        class Game:
            def __init__(self):
                self.calls = []

            def rpc(self, method, params=None, **kwargs):
                self.calls.append((method, copy.deepcopy(params)))
                if method == "resolve_plan_actions":
                    return {
                        "revision": "1:0:5",
                        "actions": [{"kind": "move", "unit_id": 1, "to": [2, 1], "ext": True}],
                        "resolved_option_count": 1,
                    }
                if method == "execute_action":
                    return {"result": {
                        "action_type": "move", "summary": "ok", "state_revision": "1:0:6",
                        "receipt_id": "rcpt_x", "changed_units": [], "changed_headquarters": [],
                        "intel_marker_changes": {"new": [], "no_longer_visible": []},
                        "action_record": {"ar_type": "move"},
                    }, "status": {"can_act": True, "phase": "agent_turn", "revision": "1:0:6"}, "revision": "1:0:6"}
                return {}

        server = MCPServer("axis", auto_launch=False, observe=False)
        game = Game()
        server.game = game
        result = server.call_tool(
            "uoc2_execute_plan", {"steps": [{"option_id": "opt_test"}], "plan_key": "p-opt"}
        )["structuredContent"]
        self.assertTrue(result["ok"])
        self.assertEqual(result["data"]["executed_count"], 1)
        self.assertEqual(game.calls[0][0], "resolve_plan_actions")
        self.assertEqual(game.calls[0][1]["plan_key"], "p-opt")
        action_call = game.calls[1]
        self.assertEqual(action_call[0], "execute_action")
        self.assertEqual(action_call[1]["action"], {"kind": "move", "unit_id": 1, "to": [2, 1], "ext": True})
        self.assertEqual(action_call[1]["detail"], "full")

    def test_include_option_ids_false_is_a_lossless_token_saver_on_server_output(self):
        original = {
            "unit": {"id": 1},
            "moves": [{
                "kind": "move", "unit_id": 1, "to": [2, 1], "ext": True, "option_id": "o123456789",
            }],
            "attacks": [], "move_count": 1, "attack_count": 0, "revision": "1:0:5",
        }

        class Game:
            def rpc(self, *args, **kwargs):
                return copy.deepcopy(original)

        server = MCPServer("axis", auto_launch=False, observe=False)
        server.game = Game()
        stripped = server.call_tool(
            "uoc2_get_unit_options", {"unit_id": 1, "include_option_ids": False}
        )["structuredContent"]["data"]
        self.assertNotIn("option_id", str(stripped))
        self.assertEqual(stripped["moves"][0],
                         {"kind": "move", "unit_id": 1, "to": [2, 1], "ext": True})
        self.assertEqual(stripped["unit"], original["unit"])
        default = server.call_tool("uoc2_get_unit_options", {"unit_id": 1})["structuredContent"]["data"]
        self.assertEqual(default, original)
        tools = {tool["name"]: tool for tool in TOOLS}
        for name in ("uoc2_list_units", "uoc2_unit_guidance", "uoc2_get_unit_options",
                     "uoc2_get_hq_options", "uoc2_get_strategic_options"):
            self.assertEqual(tools[name]["inputSchema"]["properties"]["include_option_ids"]["default"], True)


class SlimReceiptTests(V050Base):
    def full_move_result(self):
        return {
            "action_type": "move",
            "action_record": {"ar_type": "move", "route": [[1, 1], [2, 2]], "native_blob": "X" * 2000},
            "changed_units": [
                {
                    "id": 1, "name": "unit-1", "faction": "axis",
                    "changes": {
                        "uv": {"from": [1, 1], "to": [2, 2]},
                        "movement_remaining": {"from": 5, "to": 0},
                        "action_points": {"from": 3, "to": 2},
                        "hq_defense": {"from": None, "to": "no_retreat"},
                    },
                },
                {
                    "id": 99, "name": "newly-seen", "faction": "allies",
                    "changes": {"now_visible": {
                        "uv": [2, 2], "steps": 3, "steps_suppressed": 1,
                        "movement_remaining": 2, "action_points": 3,
                        "hq_defense": "rearguard", "entrenchment": 1,
                        "in_supply": True, "in_hq_range": True,
                        "specialists": ["HUGE_FULL_SNAPSHOT_ONLY"],
                    }},
                },
                {"id": 98, "name": "lost-contact", "faction": "allies", "removed_from_view_after_action": True},
            ],
            "changed_headquarters": [
                {"id": 21, "name": "HQ", "changes": {"command_points": {"from": 3, "to": 2}}}
            ],
            "events": {"acc_prisoners": 2, "raw_event_blob": "Y" * 1000},
            "state_revision": "1:0:6",
            "intel_marker_changes": {"new": [{"uv": [2, 2], "nationality": "us"}], "no_longer_visible": []},
            "move_outcome": {
                "requested_to": [2, 1], "actual_to": [2, 2], "reached_requested_destination": False,
                "movement_points_match_plan": False, "action_points_match_plan": True,
            },
            "summary": "Unit 1 moved to [2, 2].",
            "visualization": {"played": True, "native_animation": "move", "wait_ms": 120},
        }

    def test_summary_is_small_retrieval_exact_and_context_bound(self):
        full = self.full_move_result()
        app = app_for_game(object())
        calls = []

        def core(*args):
            calls.append(args)
            return copy.deepcopy(full)

        with patch.dict(D, {"_execute_action_core": core}):
            slim = D["execute_action"](app, "axis", {"kind": "move"}, detail="summary")
        rid = slim["receipt_id"]
        self.assertEqual(slim["detail"], "summary")
        self.assertTrue(slim["detail_available"])
        self.assertEqual(slim["action_type"], "move")
        self.assertEqual(slim["state_revision"], "1:0:6")
        self.assertEqual(slim["move_outcome"], full["move_outcome"])
        self.assertNotIn("action_record", slim)
        self.assertNotIn("events", slim)
        self.assertEqual(slim["changed_headquarters"], full["changed_headquarters"])
        self.assertEqual(slim["intel_marker_changes"], full["intel_marker_changes"])
        self.assertEqual([u["id"] for u in slim["changed_units"]], [1, 99, 98])
        new_state = slim["changed_units"][1]["changes"]["now_visible"]
        self.assertEqual(new_state["steps"], 3)
        self.assertEqual(new_state["hq_defense"], "rearguard")
        self.assertNotIn("specialists", new_state)
        self.assertTrue(slim["changed_units"][2]["removed_from_view_after_action"])
        self.assertEqual(slim["changed_units"][0]["changes"]["action_points"], {"from": 3, "to": 2})
        without_record_guards = [
            "unexpected_position",
            "unexpected_action_points",
            "new_enemy",
            "new_intel_marker",
            "friendly_unit_lost",
        ]
        self.assertEqual(evaluate_stop_conditions(slim, without_record_guards, "axis"), [
            "unexpected_position", "unexpected_action_points", "new_enemy", "new_intel_marker",
        ])
        with self.assertRaisesRegex(ValueError, "full action_record"):
            evaluate_stop_conditions(slim, DEFAULT_STOP_ON, "axis")
        summary = summarize_plan_step(slim, "axis")
        self.assertEqual(summary["move_outcome"]["actual_to"], [2, 2])
        self.assertEqual(summary["changed_unit_ids"], [1, 99, 98])
        self.assertEqual(summary["new_enemy_ids"], [99])
        self.assertEqual(summary["lost_contact_enemy_ids"], [98])

        detail = D["get_action_detail"](app, "axis", rid)
        self.assertEqual(detail["detail"], "full")
        self.assertEqual(detail["receipt_id"], rid)
        self.assertEqual(detail["stored_at_revision"], "1:0:6")
        self.assertEqual(detail["receipt"], full)
        with self.assertRaises(D["DomainError"]) as caught:
            D["get_action_detail"](app, "allies", rid)
        self.assertEqual(caught.exception.code, "receipt_context_mismatch")
        with self.assertRaises(D["DomainError"]) as caught:
            D["get_action_detail"](app_for_game(object()), "axis", rid)
        self.assertEqual(caught.exception.code, "receipt_context_mismatch")

        with patch.dict(D, {"_execute_action_core": core}):
            immediate = D["execute_action"](app, "axis", {"kind": "move"}, detail="full")
        self.assertEqual(immediate["detail"], "full")
        self.assertEqual(immediate["action_record"], full["action_record"])
        rebuilt = {k: v for k, v in immediate.items() if k not in {"receipt_id", "detail", "detail_available"}}
        self.assertEqual(rebuilt, full)
        self.assertNotEqual(immediate["receipt_id"], rid)

    def test_invalid_detail_does_not_execute_and_eviction_restart_are_explicit(self):
        app = app_for_game(object())
        calls = []

        def core(*args):
            calls.append(args)
            return {"action_type": "move", "summary": "ok", "state_revision": f"1:0:{len(calls)+1}",
                    "changed_units": [], "changed_headquarters": []}

        with patch.dict(D, {"_execute_action_core": core}):
            with self.assertRaises(D["DomainError"]) as caught:
                D["execute_action"](app, "axis", {"kind": "move"}, detail="everything")
        self.assertEqual(caught.exception.code, "invalid_argument")
        self.assertEqual(calls, [])
        with patch.dict(D, {"_execute_action_core": core, "_RECEIPT_REGISTRY_LIMIT": 2}):
            receipts = [
                D["execute_action"](app, "axis", {"kind": "move"})["receipt_id"]
                for _ in range(3)
            ]
        self.assertEqual(len(D["_RECEIPT_REGISTRY"]), 2)
        with self.assertRaises(D["DomainError"]) as caught:
            D["get_action_detail"](app, "axis", receipts[0])
        self.assertEqual(caught.exception.code, "receipt_expired")
        self.assertEqual(caught.exception.details["reason"], "evicted_from_bounded_cache")
        with self.assertRaises(D["DomainError"]) as caught:
            D["get_action_detail"](app, "axis", "rcpt_never_issued")
        self.assertEqual(caught.exception.code, "receipt_not_found")
        # Simulate bridge restart/hot reload: IDs unknown, not silently regenerated.
        D["_RECEIPT_REGISTRY"].clear()
        D["_RECEIPT_EXPIRED"].clear()
        with self.assertRaises(D["DomainError"]) as caught:
            D["get_action_detail"](app, "axis", receipts[-1])
        self.assertEqual(caught.exception.code, "receipt_not_found")
        self.assertEqual(caught.exception.details["reason"], "unknown_or_bridge_restarted")


class SituationDeltaTests(V050Base):
    def setUp(self):
        super().setUp()
        self.view = R.FieldAccuracyTests().enriched_view()
        self.world = types.SimpleNamespace(game_proxy=types.SimpleNamespace(_game=self.view._game))
        self.ctrl = types.SimpleNamespace(world_ctrl=self.world)
        self.app = types.SimpleNamespace(locale=APP.locale, ctrl=self.ctrl)
        self.replacements = {
            "_require_agent_turn": lambda app, seat, allow_finished=False: (self.world, self.view),
            "get_status": lambda app, seat: {"phase": "agent_turn", "can_act": True, "finished": False},
        }

    def read(self, **kwargs):
        with patch.dict(D, self.replacements):
            return D["get_situation"](self.app, "allies", **kwargs)

    def mutate(self):
        view = self.view
        view._game.ar_ord = 58
        view.friendly.uv = (2, 1)
        view.friendly.act_st = 3
        view.enemy.kia = True
        new_enemy = T.make_unit(12, "axis", (2, 2), steps=2, max_steps=4, suppressed=1)
        view.get_visible_units = lambda: [view.friendly, view.enemy, new_enemy]
        view.own_hq.cp = 1
        view.get_visible_supply_hubs = lambda: [
            types.SimpleNamespace(id=71, uv=(1, 2), faction="allies", name_brief="Depot One"),
            types.SimpleNamespace(id=74, uv=(3, 1), faction="allies", name_brief="New Depot"),
        ]
        view.get_intel_markers = lambda *args: [
            types.SimpleNamespace(uv=(3, 1), nationality="us", desc_unit_type="armor", weak=False, hq_id=77)
        ]
        view.terrain[(1, 1)].fort = "destroyed"
        view.get_weather_data = lambda: {(1, 1): "snow"}
        view.get_visible_stragglers = lambda: [
            types.SimpleNamespace(
                uv=(1, 1), faction="allies", st=1, nationality="us", equipment=None, blocks_movements=False
            ),
            types.SimpleNamespace(
                uv=(2, 2), faction="axis", st=3, nationality="de", equipment="armor", blocks_movements=True
            ),
        ]
        view.get_movement_view_data = lambda: {
            (1, 1): types.SimpleNamespace(zoc=True, min_3=False, is_empty=False),
            (2, 1): types.SimpleNamespace(zoc=True, min_3=False, is_empty=True),
            (3, 1): types.SimpleNamespace(zoc=True, min_3=False, is_empty=False),
        }
        view.prestige = 90

    def test_full_then_delta_lists_only_explicit_changed_records_and_reuses_token(self):
        full = self.read(bbox=[1, 1, 4, 2], overlays=["movement", "supply"])
        self.assertTrue(full["view_token"].startswith("view_"))
        self.assertEqual(full["view_cache"]["format"], "uoc2.situation.v2")
        self.assertTrue(full["view_cache"]["snapshot_addressed"])
        self.assertTrue(full["view_cache"]["immutable_baselines"])
        self.assertNotIn("view_token", D["_SITUATION_BASELINES"][full["view_token"]]["result"])
        self.assertNotIn("delta", full)
        self.assertEqual(len(D["_SITUATION_BASELINES"]), 1)
        token = full["view_token"]
        same = self.read(bbox=[1, 1, 4, 2], overlays=["movement", "supply"], delta=True, since_view_token=token)
        self.assertEqual(same["mode"], "delta")
        self.assertTrue(same["delta"]["applied"])
        self.assertFalse(same["delta"]["changed"])
        self.assertEqual(same["delta"]["changes"], {})
        self.assertEqual(same["view_token"], token)

        self.mutate()
        delta = self.read(bbox=[1, 1, 4, 2], overlays=["movement", "supply"], delta=True, since_view_token=token)
        self.assertEqual(delta["mode"], "delta")
        self.assertEqual(delta["revision"], "2:0:58")
        self.assertEqual(delta["base_revision"], "2:0:57")
        self.assertNotEqual(delta["view_token"], token)
        self.assertTrue(delta["delta"]["applied"])
        self.assertTrue(delta["delta"]["changed"])
        changes = delta["delta"]["changes"]
        for omitted in ("map_layers", "notable_hexes", "facilities", "transport", "legend"):
            self.assertNotIn(omitted, delta)
        for section in ("map_cells", "notable_hexes", "visibility_changes", "forts", "weather", "facilities", "stragglers", "overlays", "topbar", "alerts"):
            self.assertIn(section, changes)
        # map cell patches are char-level and include FOW/intel, fort and weather changes.
        changed_map = {(tuple(item["uv"]), field) for item in changes["map_cells"] for field in item["fields"]}
        self.assertIn(((1, 1), "forts"), changed_map)
        self.assertIn(((1, 1), "weather"), changed_map)
        self.assertIn(((4, 1), "visibility"), changed_map)
        self.assertIn(((3, 1), "facilities"), changed_map)
        # Appearing/moving is explicit; lost contact is not called destroyed.
        vis = changes["visibility_changes"]
        self.assertEqual([(e["kind"], e["id"]) for e in vis["appeared"]], [("unit", 12)])
        self.assertEqual([(e["kind"], e["id"]) for e in vis["no_longer_visible"]], [("unit", 11)])
        self.assertEqual(vis["no_longer_visible"][0]["last_known_uv"], [3, 1])
        self.assertEqual(vis["moved"], [{"kind": "unit", "id": 1, "from": [1, 1], "to": [2, 1]}])
        notable = changes["notable_hexes"]
        self.assertIn([1, 1], notable["removed"])
        self.assertIn([2, 1], [entry["uv"] for entry in notable["added"]])
        self.assertIn([2, 2], [entry["uv"] for entry in notable["added"]])
        added_states = {tuple(entry["uv"]): entry for entry in notable["added"]}
        self.assertEqual(added_states[(2, 1)]["friendly_units"][0]["uv"], [2, 1])
        self.assertEqual(added_states[(2, 2)]["visible_enemy_units"][0]["id"], 12)
        # Public intel never retains native hq_id in a delta either.
        self.assertNotIn("hq_id", str(changes["facilities"]["intel_markers"]))
        self.assertEqual(changes["facilities"]["supply_hubs"]["added"][0]["id"], 74)
        intel = changes["facilities"]["intel_markers"]
        self.assertEqual(intel["added"][0]["uv"], [3, 1])
        self.assertNotIn("hq_id", intel["added"][0])
        self.assertEqual(intel["removed"][0]["uv"], [4, 1])
        self.assertEqual([item["uv"] for item in changes["stragglers"]["added"]], [[2, 2]])
        self.assertEqual([item["uv"] for item in changes["stragglers"]["removed"]], [[3, 1]])
        self.assertEqual(changes["forts"]["added"][0]["fort"], "destroyed")
        self.assertEqual({item["weather"] for item in changes["weather"]["added"]}, {"snow"})
        self.assertEqual([item["uv"] for item in changes["weather"]["removed"]], [[3, 1]])
        self.assertEqual(list(changes["overlays"]), ["movement"])
        self.assertEqual(changes["topbar"]["prestige"], 90)
        self.assertEqual(changes["alerts"]["own_low_strength_units"], [])
        self.assertNotIn("ui_messages", changes)
        self.assertIn("map tile(s)", delta["delta"]["summary"])
        self.assertIn("moved 1", delta["delta"]["summary"])

        next_token = delta["view_token"]
        self.assertEqual(D["_SITUATION_BASELINES"][next_token]["revision"], "2:0:58")
        unchanged = self.read(bbox=[1, 1, 4, 2], overlays=["movement", "supply"], delta=True, since_view_token=next_token)
        self.assertTrue(unchanged["delta"]["applied"])
        self.assertFalse(unchanged["delta"]["changed"])
        self.assertEqual(unchanged["view_token"], next_token)

    def test_scope_missing_context_rewind_and_eviction_return_explicit_full_fallback(self):
        full = self.read(bbox=[1, 1, 4, 2])
        token = full["view_token"]
        scoped = self.read(bbox=[1, 1, 3, 1], delta=True, since_view_token=token)
        self.assertNotIn("mode", scoped)
        self.assertEqual(scoped["delta"]["reason"], "scope_changed")
        self.assertFalse(scoped["delta"]["applied"])
        self.assertTrue(scoped["delta"]["full_returned"])
        self.assertIn("map_layers", scoped)
        self.assertEqual(scoped["view_token"], self.read(bbox=[1, 1, 3, 1])["view_token"])

        missing = self.read(delta=True, since_view_token="view_unknown")
        self.assertEqual(missing["delta"]["reason"], "baseline_not_found")
        self.assertIn("map_layers", missing)

        # The same opaque token presented under another seat is rejected, no baseline content leaks.
        other = self.read(delta=True, since_view_token=token)
        self.assertTrue(other["delta"]["applied"])
        with patch.dict(D, {"_require_agent_turn": lambda app, seat, allow_finished=False: (self.world, self.view), "get_status": lambda app, seat: {"phase": "agent_turn", "can_act": True, "finished": False}}):
            wrong_seat = D["get_situation"](self.app, "axis", delta=True, since_view_token=token)
        self.assertEqual(wrong_seat["delta"]["reason"], "baseline_context_changed")
        self.assertIn("map_layers", wrong_seat)

        fresh = self.read()  # full default scope
        self.view._game.ar_ord = 50
        rewound = self.read(delta=True, since_view_token=fresh["view_token"])
        self.assertEqual(rewound["delta"]["reason"], "state_rewound_rebuild")
        self.assertEqual(rewound["revision"], "2:0:50")
        self.assertIn("map_layers", rewound)

    def test_undo_invalidates_baselines_and_bounded_eviction_is_explicit(self):
        full = self.read()
        token = full["view_token"]
        undo_full = {"action_type": "undo", "summary": "Undid move.", "state_revision": "2:0:56",
                     "changed_units": [], "changed_headquarters": [], "events": {}}
        with patch.dict(D, {"_execute_action_core": lambda *args: copy.deepcopy(undo_full)}):
            slim = D["execute_action"](self.app, "allies", {"kind": "undo"})
        self.assertEqual(slim["action_type"], "undo")
        self.assertNotIn(token, D["_SITUATION_BASELINES"])
        self.assertIn(token, D["_SITUATION_EXPIRED"])
        fallback = self.read(delta=True, since_view_token=token)
        self.assertEqual(fallback["delta"]["reason"], "baseline_expired")
        self.assertTrue(fallback["delta"]["full_returned"])
        self.assertIn("map_layers", fallback)

        D["_SITUATION_BASELINES"].clear()
        D["_SITUATION_EXPIRED"].clear()
        with patch.dict(D, {"_SITUATION_BASELINE_LIMIT": 2}):
            first = self.read()
            self.read(overlays=["movement"])
            self.read(overlays=["supply"])
            self.assertEqual(len(D["_SITUATION_BASELINES"]), 2)
            expired = self.read(delta=True, since_view_token=first["view_token"])
        self.assertEqual(expired["delta"]["reason"], "baseline_expired")
        self.assertIn("map_layers", expired)

    def test_pure_diff_reports_transport_edge_add_remove_and_no_op(self):
        edge_a = {"from": [1, 1], "to": [2, 1], "direction": 0, "uvt": [1, 1, 0]}
        edge_b = {"from": [2, 1], "to": [3, 1], "direction": 1, "uvt": [2, 1, 1]}
        previous = {
            "map_layers": [], "notable_hexes": [], "forts": [], "weather": [], "stragglers": [],
            "facilities": {}, "overlays": {"requested": []}, "visibility_available": False,
            "transport": {"available": {"roads": True}, "roads": [edge_a], "rail": [], "rivers": [], "functional_bridges": []},
        }
        current = copy.deepcopy(previous)
        current["transport"]["roads"] = [edge_b]
        current["transport"]["available"]["roads"] = False
        changes = D["_diff_situation"](previous, current)
        self.assertEqual(changes["transport"]["roads"]["added"], [edge_b])
        self.assertEqual(changes["transport"]["roads"]["removed"], [edge_a])
        self.assertEqual(changes["transport"]["available"]["to"], {"roads": False})
        self.assertNotIn("rail", changes["transport"])
        self.assertEqual(D["_diff_situation"](current, copy.deepcopy(current)), {})


class ServerAndBridgeRoutingV050Tests(V050Base):
    def test_server_forwards_delta_token_plan_detail_and_receipt_retrieval(self):
        calls = []

        class Game:
            def rpc(self, method, params=None, **kwargs):
                calls.append((method, copy.deepcopy(params)))
                if method == "get_situation":
                    return {"mode": "delta"}
                if method == "execute_action":
                    return {
                        "result": {"receipt_id": "rcpt_x", "detail": "summary", "changed_units": [],
                                   "changed_headquarters": [], "action_type": "move", "state_revision": "1:0:2"},
                        "status": {"can_act": True, "phase": "agent_turn", "animating": False},
                    }
                return {"receipt_id": "rcpt_x", "detail": "full", "receipt": {"action_type": "move"}}

        server = MCPServer("allies", auto_launch=False, observe=False)
        server.game = Game()
        out = server.call_tool("uoc2_get_situation", {
            "bbox": [1, 1, 3, 1], "overlays": ["movement"], "delta": True, "since_view_token": "view_old",
        })
        self.assertFalse(out["isError"])
        self.assertEqual(calls[-1], ("get_situation", {
            "seat": "allies", "bbox": [1, 1, 3, 1], "overlays": ["movement"],
            "delta": True, "since_view_token": "view_old",
        }))
        bad = server.call_tool("uoc2_get_situation", {"since_view_token": "view_old"})
        self.assertTrue(bad["isError"])
        self.assertIn("delta=true", bad["content"][0]["text"])
        server.call_tool("uoc2_execute_action", {
            "action": {"option_id": "opt_x"}, "detail": "full", "idempotency_key": "k", "expected_revision": "1:0:1",
        })
        method, params = calls[-1]
        self.assertEqual(method, "execute_action")
        self.assertEqual(params["detail"], "full")
        self.assertEqual(params["action"], {"option_id": "opt_x"})
        got = server.call_tool("uoc2_get_action_detail", {"receipt_id": "rcpt_x"})["structuredContent"]
        self.assertTrue(got["ok"])
        self.assertEqual(got["data"]["detail"], "full")
        self.assertEqual(calls[-1], ("get_action_detail", {"seat": "allies", "receipt_id": "rcpt_x"}))
        tools = {tool["name"]: tool for tool in TOOLS}
        situation = tools["uoc2_get_situation"]["inputSchema"]["properties"]
        self.assertEqual(situation["delta"]["default"], False)
        self.assertIn("since_view_token", situation)
        self.assertIn("delta.applied=false", tools["uoc2_get_situation"]["description"])

    def test_bridge_dispatch_forwards_delta_and_receipt_detail_without_turn_gate(self):
        app = object()
        seen = []

        def get_situation(app_arg, seat, bbox, overlays=None, *, delta=False, since_view_token=None):
            seen.append(("situation", seat, bbox, overlays, delta, since_view_token))
            return {"mode": "delta" if delta else "full"}

        def get_action_detail(app_arg, seat, receipt_id):
            seen.append(("detail", seat, receipt_id))
            return {"receipt_id": receipt_id, "detail": "full"}

        domain = types.SimpleNamespace(
            get_situation=get_situation, get_action_detail=get_action_detail
        )
        with patch.object(BRIDGE, "_game_app", return_value=app), patch.object(BRIDGE, "_domain", return_value=domain):
            result = BRIDGE._dispatch("get_situation", {
                "seat": "axis", "bbox": [1, 1, 2, 2], "overlays": ["supply"],
                "delta": True, "since_view_token": "view_t",
            })
            detail = BRIDGE._dispatch("get_action_detail", {"seat": "axis", "receipt_id": "rcpt_t"})
        self.assertEqual(result, {"mode": "delta"})
        self.assertEqual(seen[0], ("situation", "axis", [1, 1, 2, 2], ["supply"], True, "view_t"))
        self.assertEqual(detail["detail"], "full")
        self.assertEqual(seen[1], ("detail", "axis", "rcpt_t"))


if __name__ == "__main__":
    unittest.main()
