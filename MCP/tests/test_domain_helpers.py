"""Pure-Python tests for bridge domain helpers (no game process needed)."""

from __future__ import annotations

import importlib.util
import sys
import types
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
DOMAIN_PATH = ROOT / "bridge" / "domain.py"


def load_domain():
    spec = importlib.util.spec_from_file_location("_uoc2_mcp_domain_test", DOMAIN_PATH)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module.__dict__


D = load_domain()


class FakeLocale:
    def get(self, key, *args):
        return f"name:{key}"


APP = types.SimpleNamespace(locale=FakeLocale())


def make_unit(**overrides):
    defaults = dict(
        id=1,
        faction="axis",
        name_brief="unit-one",
        type="ger_pz_42",
        type_brief="ger_pz_42_brief",
        uv=(1, 1),
        hq_id=10,
        act_st=3,
        max_st=7,
        sup_st=0,
        attack=9,
        defense=5,
        armor=6,
        armor_def=False,
        movement="mobile",
        mp=5,
        move=5,
        exp=2,
        xp=100,
        entr=0,
        in_supply_standard=True,
        in_hq_range=True,
        oversupply=False,
        supply_dump=False,
        phasing=True,
        supply=3,
        supplied_by=0,
        losses=0,
        retreated=0,
        specs=[],
        kia=False,
    )
    defaults.update(overrides)
    return types.SimpleNamespace(**defaults)


class FakeRoutes:
    def __init__(self, keys, nodes, paths):
        self._keys = list(keys)
        self._nodes = nodes
        self._paths = paths

    def get_keys(self):
        return list(self._keys)

    def get(self, uv):
        return self._nodes.get(uv)

    def route_to(self, uv):
        return self._paths.get(uv)


class FakeView:
    def __init__(self, *, occupied):
        self.view_faction = "axis"
        self.unit = make_unit()
        self.enemy = make_unit(id=2, faction="allies", uv=(4, 4), phasing=False)
        self.occupied = set(occupied)
        self.nodes = {
            (1, 1): types.SimpleNamespace(mp=5, distance=0, route_length=0, traffic_length=0),
            (2, 2): types.SimpleNamespace(mp=4, distance=1, route_length=1, traffic_length=0),
            (3, 3): types.SimpleNamespace(mp=3, distance=2, route_length=2, traffic_length=0),
        }
        self.paths = {
            (1, 1): [(1, 1)],
            (2, 2): [(1, 1), (2, 2)],
            (3, 3): [(1, 1), (2, 2), (3, 3)],
        }

    def get_unit(self, unit_id):
        if int(unit_id) == 1:
            return self.unit
        if int(unit_id) == 2:
            return self.enemy
        return None

    def is_unit_actionable(self, unit_id, real_unit=True):
        return int(unit_id) == 1 and real_unit

    def has_unit_at_uv(self, uv):
        return tuple(uv) in self.occupied

    def move_route(self, unit_id):
        return FakeRoutes(self.nodes, self.nodes, self.paths)

    def get_visible_units(self):
        return [self.unit, self.enemy]

    def combat_possible(self, attacker_id, defender_id):
        return False


class DomainHelperTests(unittest.TestCase):
    def test_unit_options_excludes_occupied_destination(self):
        view = FakeView(occupied={(2, 2)})
        result = D["_unit_options"](APP, view, view.unit)
        destinations = [tuple(move["to"]) for move in result["moves"]]
        self.assertNotIn((2, 2), destinations)
        self.assertIn((3, 3), destinations)
        self.assertNotIn((1, 1), destinations)  # origin is not a move option
        self.assertEqual(result["moves"][0]["mp_after"], 3)
        self.assertEqual(result["attack_count"], 0)

    def test_move_match_rejects_occupied_before_game_call(self):
        view = FakeView(occupied={(2, 2)})
        with self.assertRaises(D["DomainError"]) as caught:
            D["_unit_move_match"](view, 1, [2, 2])
        self.assertEqual(caught.exception.code, "illegal_action")
        self.assertIn("occupies", caught.exception.message)

    def test_move_match_rejects_unreachable_destination(self):
        view = FakeView(occupied=set())
        with self.assertRaises(D["DomainError"]) as caught:
            D["_unit_move_match"](view, 1, [9, 9])
        self.assertEqual(caught.exception.code, "illegal_action")

    def test_move_match_returns_route_and_node(self):
        view = FakeView(occupied=set())
        unit, destination, (route, node) = D["_unit_move_match"](view, 1, [2, 2])
        self.assertEqual(unit.id, 1)
        self.assertEqual(destination, (2, 2))
        self.assertEqual(route, [(1, 1), (2, 2)])
        self.assertEqual(node.mp, 4)

    def test_state_diff_reports_only_changes(self):
        before = {"uv": [1, 2], "steps": 3, "in_supply": True}
        after = {"uv": [1, 3], "steps": 3, "in_supply": False}
        self.assertEqual(
            D["_state_diff"](before, after),
            {
                "uv": {"from": [1, 2], "to": [1, 3]},
                "in_supply": {"from": True, "to": False},
            },
        )
        self.assertEqual(D["_state_diff"](before, before.copy()), {})
        self.assertEqual(D["_state_diff"](None, after), {"now_visible": after})

    def test_combat_summary_contains_only_plain_values(self):
        odds = types.SimpleNamespace(
            att_total=20,
            dfe_total=12,
            raw_odds=0.5,
            odds=4.2,
            att_loss_odds=5.2,
            dfe_loss_odds=4.2,
            att_killed=0,
            att_suppressed=1,
            dfe_killed=2,
            dfe_suppressed=0,
            retreat_prob=0.7,
            overrun_prob=0.1,
            destr_prob=0.0,
            att_stragglers=0,
            dfe_stragglers=1,
            att_xp=10,
            dfe_xp=0,
            att=types.SimpleNamespace(id=7),
            dfe=types.SimpleNamespace(id=8),
        )
        result = D["_combat_summary"](APP, odds)
        self.assertEqual(result["att_total"], 20)
        self.assertEqual(result["attacker"], {"id": 7})
        self.assertEqual(result["defender"], {"id": 8})
        self.assertNotIn("game", result)

    def test_combat_forecast_speaks_player_language(self):
        summary = {
            "att_total": 27,
            "dfe_total": 19,
            "att_killed": 0,
            "att_suppressed": 0,
            "dfe_killed": 2,
            "dfe_suppressed": 1,
            "retreat_prob": 0.9,
            "overrun_prob": 0.5,
            "destr_prob": 0.0,
            "att_stragglers": 0,
            "dfe_stragglers": 2,
        }
        result = D["_combat_forecast"](summary)
        self.assertIn("defender projected to lose 2 steps", result["summary"])
        self.assertIn("90% chance the defender retreats", result["summary"])
        self.assertIn("not guaranteed", result["summary"])
        self.assertFalse(result["guaranteed"])
        self.assertIn("randomized", result["forecast_note"])
        self.assertTrue(D["_forecast_short"](summary).startswith("projected:"))
        brief = D["_combat_forecast_brief"](result)
        self.assertFalse(brief["guaranteed"])
        self.assertIn("not a guaranteed result", brief["forecast_note"])
        self.assertEqual(result["retreat_chance_percent"], 90)
        self.assertNotIn("raw_odds", result)
        self.assertNotIn("dfe_loss_odds", result)

    def test_semantic_events_for_move_and_combat(self):
        move_result = {
            "action_type": "move",
            "action_record": {"unit_id": 7, "route": [[1, 1], [2, 2]]},
            "changed_units": [
                {
                    "id": 7,
                    "name": "unit",
                    "faction": "axis",
                    "changes": {"movement_remaining": {"from": 5, "to": 4}},
                }
            ],
        }
        move_event = D["semantic_events"](move_result)[0]
        self.assertEqual(move_event["type"], "move")
        self.assertEqual(move_event["from"], [1, 1])
        self.assertEqual(move_event["to"], [2, 2])
        self.assertIn("movement points 5→4", move_event["summary"])
        combat_result = {
            "action_type": "combat",
            "action_record": {
                "att_id": 7,
                "dfe_id": 8,
                "dfe_killed": 2,
                "att_killed": 0,
                "dfe_suppressed": 0,
                "att_suppressed": 0,
                "retreat": True,
                "captured_objectives": [4],
            },
            "changed_units": [{"id": 8, "name": "enemy", "faction": "allies"}],
        }
        events = D["semantic_events"](combat_result)
        self.assertEqual([event["type"] for event in events], ["combat", "objective"])
        self.assertIn("enemy losses 2 steps", events[0]["summary"])
        self.assertEqual(events[1]["objective_id"], 4)

    def test_hq_lookup_normalises_coordinates_and_checks_arguments(self):
        result = D["_normalise_hq_lookup"](
            "recon_in_force", {"hq_id": "1", "unit_id": 2, "to": ["3", "4"]}
        )
        self.assertEqual(
            result,
            {"kind": "recon_in_force", "hq_id": 1, "unit_id": 2, "to": [3, 4]},
        )
        with self.assertRaises(D["DomainError"]) as caught:
            D["_normalise_hq_lookup"]("recon_in_force", {"hq_id": 1})
        self.assertEqual(caught.exception.code, "invalid_argument")


if __name__ == "__main__":
    unittest.main()
