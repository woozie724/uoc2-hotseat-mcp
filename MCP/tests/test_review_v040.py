"""Regression coverage for the v0.4.0 report-driven MCP optimisations."""

from __future__ import annotations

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
from uoc2_mcp.compact import TABLE_KEY, compact_data, decode_data, pack_rows, unpack_rows  # noqa: E402
from uoc2_mcp.planner import (  # noqa: E402
    DEFAULT_STOP_ON,
    evaluate_stop_conditions,
    summarize_plan_step,
)
from uoc2_mcp.server import ACTION_SCHEMA, MCPServer, TOOLS  # noqa: E402


D = T.D
APP = T.APP


class CompactCodecTests(unittest.TestCase):
    def test_columnar_roundtrip_keeps_order_nulls_duplicates_and_action_fields(self):
        rows = [
            {
                "kind": "move",
                "unit_id": 7,
                "to": [10 + index, 20],
                "mp_after": index % 3,
                "ext": index % 2 == 0,
                "optional": None if index % 4 == 0 else ("x" if index % 3 == 0 else "same"),
            }
            for index in range(36)
        ]
        rows.append(dict(rows[3]))
        encoded = pack_rows(rows)
        self.assertIsInstance(encoded, dict)
        self.assertEqual(encoded[TABLE_KEY], "uoc2.table.v1")
        wire = json.loads(json.dumps(encoded, ensure_ascii=False))
        self.assertEqual(unpack_rows(wire), rows)
        self.assertLess(len(json.dumps(encoded, separators=(",", ":"))), len(json.dumps(rows, separators=(",", ":"))))

    def test_mixed_schemas_and_strategic_option_groups_roundtrip(self):
        mixed = [
            {"id": 1, "fields": {"a": None, "b": [1, 2]}},
            {"id": 2, "fields": {"a": True, "b": [1, 2]}},
            {"other": "row"},
            {"id": 3, "fields": {"a": False, "b": [1, 2]}},
        ] * 8
        self.assertEqual(unpack_rows(pack_rows(mixed)), mixed)
        original = {
            "revision": "2:0:9",
            "options": {
                "theater_assets": [{"kind": "air_attack", "target_id": i} for i in range(12)],
                "cards": [],
            },
            "cards_in_hand": [],
        }
        compact = compact_data(original)
        self.assertTrue(compact["_compact"]["lossless"])
        self.assertEqual(decode_data(json.loads(json.dumps(compact))), original)
        self.assertEqual(compact_data({"small": [{"x": 1}]})["small"], [{"x": 1}])

    def test_server_compact_option_is_lossless_and_not_forwarded_to_game(self):
        original = {
            "unit": {"id": 7},
            "moves": [
                {"kind": "move", "unit_id": 7, "to": [10 + i, 20], "mp_after": i % 3, "ext": True}
                for i in range(25)
            ],
            "attacks": [],
            "move_count": 25,
            "attack_count": 0,
            "revision": "1:0:4",
        }
        seen = []

        class Game:
            def rpc(self, method, params=None, **kwargs):
                seen.append((method, dict(params or {})))
                return original

        server = MCPServer("axis", auto_launch=False, observe=False)
        server.game = Game()
        response = server.call_tool(
            "uoc2_get_unit_options", {"unit_id": 7, "compact": True}
        )["structuredContent"]
        self.assertTrue(response["ok"])
        data = response["data"]
        self.assertEqual(data["moves"][TABLE_KEY], "uoc2.table.v1")
        self.assertEqual(decode_data(data), original)
        self.assertNotIn("compact", seen[0][1])

        server.game = Game()
        plain = server.call_tool("uoc2_get_unit_options", {"unit_id": 7})["structuredContent"]["data"]
        self.assertEqual(plain, original)
        tools = {tool["name"]: tool for tool in TOOLS}
        for name in (
            "uoc2_list_units",
            "uoc2_unit_guidance",
            "uoc2_get_unit_options",
            "uoc2_get_hq_options",
            "uoc2_get_strategic_options",
        ):
            prop = tools[name]["inputSchema"]["properties"]["compact"]
            self.assertEqual(prop["type"], "boolean")
            self.assertIn("lossless", tools[name]["description"].lower())
        self.assertEqual(ACTION_SCHEMA["properties"]["ext"]["default"], True)
        self.assertIn("extended", ACTION_SCHEMA["description"])


class FieldAccuracyTests(unittest.TestCase):
    def enriched_view(self):
        view = T.InfoParitySituationView()
        hidden = {(2, 1), (3, 2), (4, 1)}
        view.get_viewer_fow_method = lambda: (lambda uv: tuple(uv) in hidden)
        view.get_movement_view_data = lambda: {
            (1, 1): types.SimpleNamespace(zoc=True, min_3=False, is_empty=False),
            (2, 1): types.SimpleNamespace(zoc=False, min_3=False, is_empty=True),
        }
        view.get_intel_markers = lambda *args: [
            types.SimpleNamespace(
                uv=(4, 1), nationality="us", desc_unit_type="infantry", weak=True, hq_id=51,
                hidden_extra="must-not-leak",
            )
        ]
        view.get_visible_stragglers = lambda: [
            types.SimpleNamespace(
                uv=(3, 1), faction="axis", st=2, nationality="de", equipment="infantry",
                blocks_movements=True, hq_id=999,
            ),
            types.SimpleNamespace(
                uv=(1, 1), faction="allies", st=1, nationality="us", equipment=None,
                blocks_movements=False,
            ),
        ]
        view.get_enemy_visible_supply_sources = lambda: [
            types.SimpleNamespace(id=73, uv=(4, 2), faction="axis", name_brief="Enemy Source")
        ]
        view.friendly.hq_defense = "no_retreat"
        view.friendly.ap = 2
        view.enemy_hq.supply = 3
        view.phasing_faction = "allies"
        view.hq_prisoner_target = lambda hid: 12 if int(hid) == 21 else None
        return view

    def test_visibility_is_independent_and_intel_and_stragglers_are_sanitized(self):
        view = self.enriched_view()
        result = D["_situation_from_view"](APP, view)
        rows = {row["v"]: row for row in result["map_layers"]}
        self.assertEqual(rows[1]["visibility"], "VKVI")
        self.assertEqual(rows[2]["visibility"], "VV?V")
        self.assertEqual(result["scope"]["bbox"], [1, 1, 4, 2])
        self.assertEqual(result["straggler_count"], 2)
        self.assertEqual(result["totals"]["visible_stragglers"], 2)
        first = result["stragglers"][0]
        self.assertEqual((first["uv"], first["faction"], first["steps"]), ([1, 1], "allies", 1))
        self.assertEqual(result["stragglers"][1]["equipment"], "infantry")
        self.assertTrue(result["stragglers"][1]["blocks_movements"])
        self.assertNotIn("hq_id", json.dumps(result["facilities"], ensure_ascii=False))
        self.assertNotIn("hq_id", json.dumps(result["stragglers"], ensure_ascii=False))
        intel = result["facilities"]["intel_markers"]
        self.assertEqual(intel, [{"uv": [4, 1], "nationality": "us", "desc_unit_type": "infantry", "weak": True}])
        self.assertEqual(result["facilities"]["enemy_supply_sources"][0]["id"], 73)
        self.assertTrue(result["legend"]["visibility"]["K"].startswith("not currently visible"))

        detailed = D["_extra_info_from_view"](APP, view, ["map"])
        self.assertEqual(detailed["map"]["intel_markers"], intel)
        self.assertNotIn("hq_id", json.dumps(detailed["map"]["intel_markers"], ensure_ascii=False))
        self.assertEqual(detailed["map"]["visible_enemy_supply_sources"][0]["id"], 73)

    def test_bbox_crops_facilities_stragglers_and_overlay_tables(self):
        view = self.enriched_view()
        result = D["_situation_from_view"](
            APP, view, [1, 1, 3, 1], ["movement", "supply"]
        )
        self.assertEqual(result["scope"]["bbox"], [1, 1, 3, 1])
        self.assertEqual(result["scope"]["per_hex_data_scoped"], True)
        self.assertEqual(result["stragglers"], [
            {"uv": [1, 1], "faction": "allies", "steps": 1, "nationality": "us", "equipment": None, "blocks_movements": False},
            {"uv": [3, 1], "faction": "axis", "steps": 2, "nationality": "de", "equipment": "infantry", "blocks_movements": True},
        ])
        self.assertEqual(result["straggler_count"], 2)
        self.assertEqual(result["totals"]["visible_stragglers"], 2)  # totals remain global
        facilities = result["facilities"]
        self.assertEqual(facilities["intel_markers"], [])
        self.assertEqual(facilities["supply_hubs"], [])
        self.assertEqual([item["uv"] for item in facilities["supply_sources"]], [[2, 1]])
        self.assertEqual(facilities["enemy_supply_sources"], [])
        self.assertEqual(facilities["airports"], {"airports": []})
        self.assertEqual(facilities["out_of_supply_hubs"], [])
        movement = result["overlays"]["movement"]
        self.assertEqual([cell["uv"] for cell in movement["cells"]], [[1, 1], [2, 1]])
        self.assertEqual(movement["zoc_uvs"], [[1, 1]])
        self.assertEqual(movement["min_3_uvs"], [])
        self.assertEqual(movement["known_empty_uvs"], [[2, 1]])
        own = result["overlays"]["own_supply_view"]
        self.assertEqual([item["uv"] for item in own["hex_icons"]], [[3, 1]])
        self.assertEqual([item["uv"] for item in own["uvs"]], [[3, 1]])
        self.assertEqual([item["uv"] for item in own["out_of_supply_units"]], [[1, 1]])
        self.assertEqual(own["out_of_supply"], [])
        self.assertEqual(own["possible_hub_positions"], [[1, 1]])
        enemy = result["overlays"]["enemy_supply_view"]
        self.assertEqual([item["uv"] for item in enemy["hex_icons"]], [[3, 1]])
        self.assertEqual(enemy["out_of_supply"], [])
        self.assertEqual(result["overlays"]["scope"], {"bbox": [1, 1, 3, 1], "only_in_scope": True})
        self.assertNotIn([4, 2], own["uvs"])
        self.assertEqual(result["forts"], [{"uv": [3, 1], "fort": 2}])

    def test_visible_defense_ap_prisoner_target_public_hq_supply_and_symbols(self):
        view = self.enriched_view()
        result = D["_situation_from_view"](APP, view)
        town = {tuple(item["uv"]): item for item in result["notable_hexes"]}[(1, 1)]
        unit = town["friendly_units"][0]
        self.assertEqual(unit["hq_defense"], "no_retreat")
        self.assertEqual(unit["action_points"], 2)
        own_hq = {tuple(item["uv"]): item for item in result["notable_hexes"]}[(1, 2)]["friendly_hqs"][0]
        self.assertEqual(own_hq["next_intel_prisoner_target"], 12)
        enemy_hq = {tuple(item["uv"]): item for item in result["notable_hexes"]}[(4, 2)]["visible_enemy_hqs"][0]
        self.assertEqual(enemy_hq["supply"], 3)
        self.assertNotIn("command_points", enemy_hq)
        for code, symbol in {
            "CTY": "#", "CDES": "r", "SWP": "%", "FSWP": "%", "MTN": "^", "FOR": "T",
            "BOC": "b", "TUN": "t", "CLR": ".", "SEA": "~",
        }.items():
            self.assertEqual(D["_terrain_symbol"](code), symbol, code)
        self.assertEqual(D["_fort_symbol"]("intact"), "F")
        self.assertEqual(D["_fort_symbol"]("destroyed"), "x")
        self.assertEqual(result["legend"]["forts"]["x"], "destroyed fortification (raw state is 'destroyed')")

    def test_deployment_phase_is_reported_accurately_without_unbound_local(self):
        view = T.SnapshotView()
        view.is_game_finished = lambda: False
        view.is_in_deployment_phase = lambda: True
        view.is_viewer_phasing = lambda: True
        view.phasing_faction = "allies"
        view.num_turns = 11
        view.hotseat = True
        ctrl = types.SimpleNamespace(
            state="active.deployment", game_proxy=types.SimpleNamespace(undo_possible=lambda: False)
        )
        app = types.SimpleNamespace(ctrl=types.SimpleNamespace(world_ctrl=ctrl), sys=types.SimpleNamespace())
        with patch.dict(D, {"_view": lambda ui, seat: view}):
            status = D["get_status"](app, "allies")
            self.assertEqual(status["phase"], "agent_deployment")
            self.assertFalse(status["can_act"])
            self.assertTrue(status["can_read"])
            self.assertEqual(status["capabilities"], {
                "normal_actions": False, "deployment_actions": False,
                "end_deployment": False, "board_reads": True,
            })
            with self.assertRaises(D["DomainError"]) as caught:
                D["_require_agent_turn"](app, "allies")
            self.assertEqual(caught.exception.code, "deployment_unsupported")
            self.assertEqual(caught.exception.details["phase"], "agent_deployment")
            self.assertEqual(D["_require_agent_turn"](app, "allies", allow_finished=True)[1], view)
            ctrl.state = "active.phasing"
            status = D["get_status"](app, "allies")
            self.assertEqual((status["phase"], status["can_act"], status["can_read"]), ("agent_deployment", False, True))
            with self.assertRaises(D["DomainError"]) as caught:
                D["_require_agent_turn"](app, "allies")
            self.assertEqual(caught.exception.code, "deployment_unsupported")


class TestRoutes:
    def __init__(self, nodes, paths):
        self.nodes, self.paths = nodes, paths

    def get_keys(self):
        return list(self.paths)

    def get(self, uv):
        return self.nodes.get(tuple(uv))

    def route_to(self, uv):
        return self.paths.get(tuple(uv))


class MoveView:
    view_faction = "axis"
    turn, phase = 1, 0

    def __init__(self):
        self.unit = T.make_unit(1, "axis", (1, 1))
        self.unit.mp, self.unit.ap, self.unit.xmove = 5, 3, 5
        self.enemy = T.make_unit(77, "allies", (2, 2))
        self.odds = types.SimpleNamespace(
            att=types.SimpleNamespace(id=1), dfe=types.SimpleNamespace(id=77),
            att_killed=1, att_suppressed=0, dfe_killed=2, dfe_suppressed=1,
            retreat_prob=0.0, overrun_prob=0.0, destr_prob=0.0,
        )
        self.ext_nodes = {
            (2, 1): types.SimpleNamespace(mp=4, distance=1, route_length=1, traffic_length=0),
            (3, 2): types.SimpleNamespace(mp=0, distance=2, route_length=2, traffic_length=0),
        }
        self.normal_nodes = {
            (2, 1): types.SimpleNamespace(mp=4, distance=1, route_length=1, traffic_length=0),
            (2, 2): types.SimpleNamespace(mp=3, distance=1, route_length=1, traffic_length=0),
            (3, 2): types.SimpleNamespace(mp=1, distance=2, route_length=2, traffic_length=0),
        }
        self.ext_paths = {
            (2, 1): [(1, 1), (2, 1)],
            (3, 2): [(1, 1), (2, 2), (3, 2)],
        }
        self.normal_paths = {
            (2, 1): [(1, 1), (2, 1)],
            (2, 2): [(1, 1), (2, 2)],
            (3, 2): [(1, 1), (2, 1), (3, 2)],
        }
        self._game = types.SimpleNamespace(ar_ord=5, route_to_data=self.route_to_data)

    def get_visible_units(self):
        return [self.unit, self.enemy]

    def get_visible_hqs(self):
        return []

    def get_visible_objectives(self):
        return []

    def get_weather_data(self):
        return {}

    def get_unit(self, unit_id):
        return self.unit if int(unit_id) == 1 else self.enemy if int(unit_id) == 77 else None

    def is_unit_actionable(self, *args):
        return True

    def has_unit_at_uv(self, uv):
        return False

    def move_route(self, unit_id, ext=True):
        return TestRoutes(self.ext_nodes if ext else self.normal_nodes, self.ext_paths if ext else self.normal_paths)

    def route_to_data(self, unit_id, route, ext):
        dest = tuple(route[-1])
        if dest == (2, 1):
            return types.SimpleNamespace(route=route, mp=4, ap=3, undoable=True, combats=[((2, 2), self.odds)])
        if dest == (3, 2):
            if ext:
                return types.SimpleNamespace(route=route, mp=0, ap=2, undoable=True, combats=[])
            return types.SimpleNamespace(route=route, mp=1, ap=1, undoable=False, combats=[])
        return types.SimpleNamespace(route=route, mp=3, ap=1, undoable=True, combats=[])


class MoveOptimisationTests(unittest.TestCase):
    def setUp(self):
        self.view = MoveView()

    def test_both_native_route_modes_are_enumerated_and_only_identical_routes_merge(self):
        result = D["_unit_options"](APP, self.view, self.view.unit)
        moves = result["moves"]
        self.assertEqual(result["move_count"], 4)
        same = [move for move in moves if move["to"] == [2, 1]]
        self.assertEqual(len(same), 1)
        self.assertEqual((same[0]["ext"], same[0]["also_legal_with"]), (True, ["normal"]))
        different = [move for move in moves if move["to"] == [3, 2]]
        self.assertEqual({(m["ext"], m["route_mode"], m["mp_after"]) for m in different}, {
            (True, "extended", 0), (False, "normal", 1),
        })
        normal_only = next(move for move in moves if move["to"] == [2, 2])
        self.assertEqual((normal_only["ext"], normal_only["route_mode"]), (False, "normal"))
        for move in moves:
            self.assertIsInstance(move["ext"], bool)

    def test_move_preview_uses_matching_mode_for_ap_undo_and_adjacent_forecasts(self):
        with patch.dict(D, {"_require_agent_turn": lambda app, seat: (object(), self.view)}):
            normal = D["preview_action"](APP, "axis", {"kind": "move", "unit_id": 1, "to": [3, 2], "ext": False})
            self.assertEqual(normal["route"], [[1, 1], [2, 1], [3, 2]])
            self.assertEqual((normal["route_mode"], normal["ext"], normal["mp_after"]), ("normal", False, 1))
            self.assertEqual(
                (
                    normal["action_points_after"],
                    normal["action_points_after_state"],
                    normal["action_points_after_native_state"],
                ),
                (1, "expended", "conversion"),
            )
            self.assertFalse(normal["undoable"])
            self.assertFalse(normal["attack_forecast_available_after_move"])
            extended = D["preview_action"](APP, "axis", {"kind": "move", "unit_id": 1, "to": [3, 2], "ext": True})
            self.assertEqual(extended["route"], [[1, 1], [2, 2], [3, 2]])
            self.assertEqual((extended["route_mode"], extended["mp_after"]), ("extended", 0))
            self.assertEqual((extended["action_points_after"], extended["action_points_after_state"], extended["undoable"]), (2, "locked", True))
            attack = D["preview_action"](APP, "axis", {"kind": "move", "unit_id": 1, "to": [2, 1]})
            self.assertTrue(attack["undoable"])
            self.assertEqual(attack["action_points_after_state"], "available")
            self.assertTrue(attack["attack_forecast_available_after_move"])
            self.assertEqual(attack["adjacent_attack_previews"], [{
                "target_uv": [2, 2], "target_id": 77, "target_name": "name:unit-77",
                "own_losses": 1, "own_suppressed": 0, "target_losses": 2, "target_suppressed": 1,
            }])
            self.assertEqual(attack["revision"], "1:0:5")
            with self.assertRaises(D["DomainError"]) as caught:
                D["preview_action"](APP, "axis", {"kind": "move", "unit_id": 1, "to": [2, 1], "ext": "yes"})
            self.assertEqual(caught.exception.code, "invalid_argument")

    def test_execute_move_reports_actual_endpoint_and_mp_ap_discrepancies(self):
        view = self.view

        class Ctrl:
            def __init__(self):
                self.game_proxy = self
                self.calls = []
                self.view = view

            def action_move(self, uid, route):
                self.calls.append((uid, route))
                view.unit.uv = (2, 2)  # native stopped short of requested [3, 2]
                view.unit.mp, view.unit.ap = 0, 3
                view._game.ar_ord = 6
                return types.SimpleNamespace(ar_type="move", unit_id=1, route=[[1, 1], [2, 2]], ar_ord=6)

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
        self.assertEqual(outcome["requested_to"], [3, 2])
        self.assertEqual(outcome["actual_to"], [2, 2])
        self.assertFalse(outcome["reached_requested_destination"])
        self.assertTrue(outcome["stopped_short_of_requested_destination"])
        self.assertEqual(outcome["actual_route"], [[1, 1], [2, 2]])
        self.assertFalse(outcome["route_matches_plan"])
        self.assertTrue(outcome["movement_points_match_plan"])
        self.assertFalse(outcome["action_points_match_plan"])
        self.assertEqual((outcome["planned_action_points_after"], outcome["observed_action_points_after"]), (2, 3))
        self.assertEqual(
            (outcome["planned_action_points_after_state"], outcome["observed_action_points_after_state"]),
            ("locked", "available"),
        )
        self.assertEqual(result["state_revision"], "1:0:6")
        self.assertEqual(evaluate_stop_conditions(result, DEFAULT_STOP_ON, "axis"), [
            "unexpected_position", "unexpected_action_points",
        ])
        summary = summarize_plan_step(result, "axis")
        self.assertEqual(summary["move_outcome"]["actual_to"], [2, 2])
        self.assertEqual(summary["changed_unit_ids"], [1])
        self.assertNotIn("action_record", summary)

    def test_hq_combat_actions_all_fire_combat_guard(self):
        for kind in ("pindown", "set_piece_attack", "suppressive_fire", "assault_crossing"):
            result = {
                "action_type": kind,
                "action_record": {"att_killed": 1, "att_id": 1, "dfe_id": 11, "hq_id": 21},
                "changed_units": [], "changed_headquarters": [],
            }
            self.assertEqual(evaluate_stop_conditions(result, ["combat", "friendly_step_loss"], "axis"), [
                "combat", "friendly_step_loss",
            ], kind)

    def test_new_intel_marker_is_a_default_replan_guard(self):
        result = {
            "action_type": "combat", "action_record": {},
            "changed_units": [], "changed_headquarters": [],
            "intel_marker_changes": {"new": [{"uv": [4, 1]}], "no_longer_visible": []},
        }
        self.assertEqual(evaluate_stop_conditions(result, DEFAULT_STOP_ON, "axis"), [
            "combat", "new_intel_marker",
        ])


class PrivacyAndFairnessTests(unittest.TestCase):
    def test_live_retreat_route_uses_native_prefix_boundary_and_fails_closed(self):
        route = [[1, 1], [2, 1], [3, 1], [4, 1]]
        hidden = lambda uv: uv[0] >= 3  # noqa: E731
        visible, meta = D["_fog_safe_retreat_route"](route, hidden)
        self.assertEqual(visible, [[1, 1], [2, 1], [3, 1]])
        self.assertTrue(meta["retreat_route_redacted"])
        self.assertNotIn("retreat_route_hidden_steps", meta)
        self.assertEqual(meta["retreat_route_visibility"], "native_prefix_through_first_obscured_tile")
        # Native helper returns the full route immediately when the endpoint is
        # visible, even if a middle tile is currently obscured.
        full, meta = D["_fog_safe_retreat_route"](route, lambda uv: uv[0] == 3)
        self.assertEqual(full, route)
        self.assertFalse(meta["retreat_route_redacted"])
        failed, meta = D["_fog_safe_retreat_route"](route, None)
        self.assertIsNone(failed)
        self.assertEqual(meta["retreat_route_visibility"], "unavailable_fail_closed")

    def test_live_history_redacts_retreat_but_postgame_replay_remains_full(self):
        record = types.SimpleNamespace(ar_ord=1, ar_type="combat", retreat_route=[[1, 1], [2, 1], [3, 1]])
        live = D["_public_history_record"](record, own=True, turn=1, phase=0)
        self.assertIsNone(live["record"]["retreat_route"])
        self.assertTrue(live["record"]["retreat_route_redacted"])
        self.assertEqual(live["record"]["retreat_route_visibility"], "live_history_fail_closed")
        post = D["_public_history_record"](record, own=True, turn=1, phase=0, actor_faction="axis", reveal=True)
        self.assertEqual(post["record"]["retreat_route"], [[1, 1], [2, 1], [3, 1]])
        self.assertEqual(post["visibility"], "postgame_full")

    def test_undo_shares_names_with_group_but_counts_are_separate_real_rows(self):
        ctrl = types.SimpleNamespace(game_proxy=types.SimpleNamespace(undo_possible=lambda: True))
        view = types.SimpleNamespace(view_faction="allies", turn=1, phase=0, _game=types.SimpleNamespace(ar_ord=1))
        context = {key: [] for key in (
            "theater_assets cards_in_hand card_store prepositioned_assets enroute_hqs enroute_units "
            "enemy_enroute_hqs enemy_enroute_units logistics pending_cards hq_upgrades"
        ).split()}
        replacements = {
            "_require_agent_turn": lambda app, seat: (ctrl, view),
            "_special_internal_options": lambda app, view: ([], [], context),
            "_direct_hqs": lambda view: [],
            "_supply_network_snapshot": lambda view: {},
        }
        with patch.dict(D, replacements):
            page = D["get_strategic_options"](APP, "allies")
        self.assertEqual(page["option_counts_by_kind"], {"undo": 1})
        self.assertEqual(page["option_counts_by_group"]["undo"], 1)
        self.assertEqual(page["option_counts"], page["option_counts_by_group"])
        self.assertEqual((page["total_option_count"], page["matching_option_count"], page["returned_option_count"]), (1, 1, 1))

        internal = [
            {"group": "security_unit", "public": {"kind": "security_unit", "to": [1, i]}}
            for i in range(3)
        ]
        ctrl.game_proxy.undo_possible = lambda: False
        replacements["_special_internal_options"] = lambda app, view: (internal, [], context)
        with patch.dict(D, replacements):
            secure = D["get_strategic_options"](APP, "allies")
        self.assertEqual(secure["option_counts_by_group"]["security_unit"], 3)
        self.assertEqual(secure["option_counts_by_kind"]["security_unit"], 3)
        self.assertEqual(secure["total_option_count"], 3)

    def test_hq_native_query_failures_are_distinct_from_no_legal_targets(self):
        branches = {"staff": [
            types.SimpleNamespace(action="no_retreat", cost=1, sp_avail=1),
            types.SimpleNamespace(action="entrenchment", cost=1, sp_avail=1),
        ]}
        hq = types.SimpleNamespace(id=21, faction="allies", branches=branches, branch_levels={})

        def fail(_hid):
            raise RuntimeError("native query broke")

        view = types.SimpleNamespace(
            view_faction="allies", get_hq=lambda hid: hq, turn=1, phase=0,
            _game=types.SimpleNamespace(ar_ord=1),
            hq_enough_cp_for_action=lambda hid, name: True,
            hq_no_retreat_units=fail,
            hq_entrenchment_units=lambda hid: [1],
            hq_move_possible=lambda hid: False,
        )
        ctrl = types.SimpleNamespace(game_proxy=types.SimpleNamespace())
        replacements = {
            "_require_agent_turn": lambda app, seat: (ctrl, view),
            "_hq_summary": lambda app, view, hq: {"id": 21},
        }
        with patch.dict(D, replacements):
            partial = D["get_hq_options"](APP, "allies", 21)
        self.assertEqual([o["unit_id"] for o in partial["options"]], [1])
        self.assertEqual(partial["option_status"], "partial")
        self.assertIsNone(partial["empty_reason"])
        self.assertIn("hq_no_retreat_units", [e["query"] for e in partial["query_errors"]])
        self.assertIn("no_retreat", [e["kind"] for e in partial["query_errors"]])

        view.hq_entrenchment_units = fail
        with patch.dict(D, replacements):
            empty = D["get_hq_options"](APP, "allies", 21)
        self.assertEqual(empty["options"], [])
        self.assertEqual(empty["option_status"], "native_query_failed")
        self.assertEqual(empty["empty_reason"], "native_query_failed")
        self.assertEqual({e["query"] for e in empty["query_errors"]}, {"hq_no_retreat_units", "hq_entrenchment_units"})

        # A healthy native query with simply no eligible units is different.
        view.hq_no_retreat_units = lambda hid: []
        view.hq_entrenchment_units = lambda hid: []
        with patch.dict(D, replacements):
            quiet = D["get_hq_options"](APP, "allies", 21)
        self.assertEqual(quiet["query_errors"], [])
        self.assertEqual(quiet["option_status"], "ok")
        self.assertEqual(quiet["empty_reason"], "no_legal_options")


class IdempotencyScopeTests(unittest.TestCase):
    def setUp(self):
        self.bridge = T.BRIDGE
        self.saved = {
            name: getattr(self.bridge, name)
            for name in ("_EVENT_LOG", "_EVENT_SEQ", "_EVENT_GAME_ID")
        }
        self.bridge._EXECUTIONS.clear()
        self.bridge._END_TURNS.clear()
        self.bridge._EVENT_LOG = []
        self.bridge._EVENT_SEQ = 0
        self.bridge._EVENT_GAME_ID = None

    def tearDown(self):
        for name, value in self.saved.items():
            setattr(self.bridge, name, value)
        self.bridge._EXECUTIONS.clear()
        self.bridge._END_TURNS.clear()

    @staticmethod
    def app_with_new_game():
        marker = object()
        app = types.SimpleNamespace(ctrl=types.SimpleNamespace(world_ctrl=types.SimpleNamespace(
            game_proxy=types.SimpleNamespace(_game=marker)
        )))
        return app

    def test_execute_replay_is_scoped_and_same_key_different_params_conflicts(self):
        domain = types.SimpleNamespace(DomainError=D["DomainError"], executes=[], ends=[])

        def status(app, seat):
            return {"turn": 1, "phase": "agent_turn", "seat": seat, "revision": "1:0:1"}

        def execute(app, seat, action, expected_revision=None, *, detail="summary"):
            domain.executes.append((seat, action, expected_revision))
            return {
                "action_type": action["kind"], "state_revision": f"1:0:{len(domain.executes)}", "summary": "ok",
                "receipt_id": f"rcpt_{len(domain.executes)}", "changed_units": [], "changed_headquarters": [],
            }

        def end_turn(app, seat, expected_revision=None):
            domain.ends.append((seat, expected_revision))
            return {"accepted": True, "previous_revision": expected_revision}

        domain.get_status = status
        domain.execute_action = execute
        domain.get_action_detail = lambda app, seat, receipt_id: {
            "receipt": {"action_type": "move", "changed_units": [], "action_record": {"ar_type": "move"}}
        }
        domain.end_turn = end_turn
        domain.semantic_events = lambda result: []
        app1 = self.app_with_new_game()
        app2 = self.app_with_new_game()
        with patch.object(self.bridge, "_game_app", return_value=app1), \
             patch.object(self.bridge, "_domain", return_value=domain):
            params = {"seat": "axis", "action": {"kind": "move", "unit_id": 1, "to": [2, 1]}, "idempotency_key": "same-key"}
            first = self.bridge._dispatch("execute_action", params)
            replay = self.bridge._dispatch("execute_action", params)
            self.assertNotIn("replayed", first)
            self.assertTrue(replay["replayed"])
            self.assertEqual(len(domain.executes), 1)
            with self.assertRaises(D["DomainError"]) as caught:
                self.bridge._dispatch("execute_action", {**params, "action": {"kind": "move", "unit_id": 1, "to": [2, 2]}})
            self.assertEqual(caught.exception.code, "idempotency_key_conflict")
            self.assertEqual(len(domain.executes), 1)
            other_seat = self.bridge._dispatch("execute_action", {**params, "seat": "allies"})
            self.assertNotIn("replayed", other_seat)
            self.assertEqual(len(domain.executes), 2)
        with patch.object(self.bridge, "_game_app", return_value=app2), \
             patch.object(self.bridge, "_domain", return_value=domain):
            new_game = self.bridge._dispatch("execute_action", params)
            self.assertNotIn("replayed", new_game)
            self.assertEqual(len(domain.executes), 3)
        with patch.object(self.bridge, "_game_app", return_value=app1), \
             patch.object(self.bridge, "_domain", return_value=domain):
            end_params = {"seat": "axis", "expected_revision": "1:0:3", "idempotency_key": "end-key"}
            first_end = self.bridge._dispatch("end_turn", end_params)
            replay_end = self.bridge._dispatch("end_turn", end_params)
            self.assertNotIn("replayed", first_end)
            self.assertTrue(replay_end["replayed"])
            self.assertEqual(len(domain.ends), 1)
            with self.assertRaises(D["DomainError"]) as caught:
                self.bridge._dispatch("end_turn", {**end_params, "expected_revision": "1:0:4"})
            self.assertEqual(caught.exception.code, "idempotency_key_conflict")
            self.assertEqual(len(domain.ends), 1)


if __name__ == "__main__":
    unittest.main()
