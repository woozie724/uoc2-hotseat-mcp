"""Regression tests for turn-start awareness and the integrated situation view."""

from __future__ import annotations

import importlib.util
import json
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]


def load_domain():
    path = ROOT / "bridge" / "domain.py"
    spec = importlib.util.spec_from_file_location("_uoc2_mcp_turn_awareness_test", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module.__dict__


D = load_domain()
_bridge_spec = importlib.util.spec_from_file_location(
    "_uoc2_mcp_bridge_turn_awareness_test", ROOT / "bridge" / "bridge.py"
)
BRIDGE = importlib.util.module_from_spec(_bridge_spec)
sys.modules[_bridge_spec.name] = BRIDGE
_bridge_spec.loader.exec_module(BRIDGE)


class FakeLocale:
    def get(self, key, *args):
        return f"name:{key}"


APP = types.SimpleNamespace(locale=FakeLocale())


def make_unit(
    uid,
    faction,
    uv,
    *,
    name=None,
    steps=4,
    max_steps=4,
    suppressed=0,
    entrenchment=0,
    in_supply=True,
    in_hq_range=True,
    weak=False,
    kia=False,
):
    return types.SimpleNamespace(
        id=uid,
        faction=faction,
        uv=uv,
        hq_id=10,
        name_brief=name or f"unit-{uid}",
        type="fake_type",
        type_brief="fake_type_brief",
        act_st=steps,
        max_st=max_steps,
        sup_st=suppressed,
        entr=entrenchment,
        in_supply_standard=in_supply,
        in_hq_range=in_hq_range,
        weak=weak,
        kia=kia,
        attack=9,
        defense=5,
        armor=0,
        armor_def=False,
        movement="foot",
        movement_max=4,
        movement_type="foot",
        mp=4,
        move=4,
        exp=0,
        xp=0,
        oversupply=False,
        supply_dump=False,
        phasing=False,
        losses=0,
        retreated=0,
        supply=3,
        supplied_by=None,
        ap=4,
        ap_start_turn=4,
        max_spec=2,
        equipment=None,
        equipment_q=None,
        loss_queue=[],
        orig_movement="foot",
        xmove=None,
        xmove_motor_pool=None,
        motor_pool=None,
        ppa_type=None,
        specs=[],
    )


class SnapshotView:
    view_faction = "allies"
    phase = 0
    turn = 1

    def __init__(self):
        self._game = types.SimpleNamespace(ar_ord=1)
        self.units = [
            make_unit(1, "allies", (1, 1), steps=4, max_steps=4, entrenchment=1),
            make_unit(2, "allies", (2, 1), steps=3, max_steps=4),
            make_unit(11, "axis", (3, 1), steps=4, max_steps=4),
            make_unit(12, "axis", (4, 1), steps=4, max_steps=4),
            make_unit(13, "axis", (5, 1), steps=4, max_steps=4),
        ]
        self.hqs = [
            types.SimpleNamespace(id=21, faction="allies", name_brief="First Army", uv=(6, 1), cp=3, max_cp=5),
        ]
        self.objectives = [
            types.SimpleNamespace(
                id=31, name_brief="Port", uv=(3, 1), faction="axis",
                captured=False, failed=False, earned=0, _points_now=0,
            )
        ]

    def get_visible_units(self):
        return list(self.units)

    def get_visible_hqs(self):
        return list(self.hqs)

    def get_visible_objectives(self):
        return list(self.objectives)


class TurnStartReportTests(unittest.TestCase):
    def setUp(self):
        D["_TURN_BASELINES"].clear()
        self.view = SnapshotView()
        self.view.owner = "axis"
        self.view.get_uv_owner = lambda uv: self.view.owner
        self.baseline = D["_remember_turn_baseline"](APP, self.view)

    def tearDown(self):
        D["_TURN_BASELINES"].clear()

    def test_first_turn_without_baseline_is_explicitly_unavailable(self):
        D["_TURN_BASELINES"].clear()
        result = D["_turn_start_report"](APP, self.view)
        self.assertFalse(result["available"])
        self.assertEqual(result["window"], "since_your_last_end_turn")
        self.assertIn("captured when the agent calls uoc2_end_turn", result["reason"])
        self.assertNotIn("changes", result)

    def test_end_turn_captures_final_own_seat_snapshot_before_handoff(self):
        view = self.view
        ctrl = types.SimpleNamespace(game_proxy=object(), _cr_end_turn=object())
        calls = []
        app = types.SimpleNamespace(
            locale=FakeLocale(),
            sys=types.SimpleNamespace(cr_run=lambda fn, proxy: calls.append((fn, proxy))),
        )
        replacements = {"_require_agent_turn": lambda app, seat: (ctrl, view)}
        with patch.dict(D, replacements):
            result = D["end_turn"](app, "allies", "1:0:1")
        self.assertTrue(result["accepted"])
        self.assertTrue(result["turn_report_baseline_captured"])
        self.assertEqual(calls, [(ctrl._cr_end_turn, ctrl.game_proxy)])
        stored = D["_TURN_BASELINES"][D["_baseline_key"](view)]
        self.assertEqual(stored["revision"], "1:0:1")
        self.assertEqual(len(stored["units"]), 5)

    def test_visible_changes_are_reported_with_conservative_fog_boundaries(self):
        view = self.view
        view.turn, view._game.ar_ord = 2, 57
        # Own unit 1 was hit; unit 2 no longer appears in this seat's view.
        view.units[0] = make_unit(1, "allies", (1, 1), steps=3, max_steps=4, suppressed=1, entrenchment=0, in_supply=False)
        view.units[1] = make_unit(2, "allies", (2, 1), kia=True)
        # Enemy 11 and 12 remain visible; 13 went out of sight.
        view.units = [u for u in view.units if u.id != 2]
        view.units[1] = make_unit(11, "axis", (3, 2), steps=4, max_steps=4)  # was at (3,1)
        view.units[2] = make_unit(12, "axis", (4, 1), steps=3, max_steps=4, suppressed=1)
        view.units[3] = make_unit(13, "axis", (9, 9), kia=True)  # hidden/KIA marker, not visible
        view.units.append(make_unit(14, "axis", (8, 2), steps=2, max_steps=4))
        view.hqs[0].cp = 2
        view.owner = "allies"  # Scenario faction stays axis.
        view.objectives[0].captured = True
        view.objectives[0]._points_now = 5
        result = D["_turn_start_report"](APP, view)
        self.assertTrue(result["available"])
        self.assertEqual(result["baseline"], {"turn": 1, "phase_index": 0, "revision": "1:0:1"})
        self.assertEqual(result["current"]["revision"], "2:0:57")
        by_kind = {}
        for change in result["changes"]:
            by_kind.setdefault(change["kind"], []).append(change)
        moved = by_kind["visible_enemy_moved"][0]
        self.assertEqual((moved["unit_id"], moved["from"], moved["to"]), (11, [3, 1], [3, 2]))
        changed = by_kind["visible_enemy_changed"][0]
        self.assertEqual(changed["unit_id"], 12)
        self.assertEqual(changed["field_changes"]["steps"], {"from": 4, "to": 3})
        self.assertEqual(changed["field_changes"]["steps_suppressed"], {"from": 0, "to": 1})
        self.assertEqual(by_kind["enemy_newly_spotted"][0]["unit_id"], 14)
        out_of_sight = by_kind["enemy_no_longer_spotted"][0]
        self.assertEqual(out_of_sight["unit_id"], 13)
        self.assertEqual(out_of_sight["last_known"]["uv"], [5, 1])
        self.assertNotIn("/current", json.dumps(out_of_sight))
        self.assertEqual(by_kind["friendly_unit_changed"][0]["unit_id"], 1)
        self.assertEqual(by_kind["friendly_unit_missing_from_view"][0]["unit_id"], 2)
        self.assertEqual(by_kind["hq_changed"][0]["field_changes"]["command_points"], {"from": 3, "to": 2})
        self.assertEqual(by_kind["objective_changed"][0]["field_changes"]["controlled_by"],
                         {"from": "axis", "to": "allies"})
        self.assertEqual(by_kind["objective_changed"][0]["field_changes"]["captured"], {"from": False, "to": True})
        # The unit marked KIA at an arbitrary point never appears in the visible snapshot.
        self.assertNotIn(13, [u.id for u in view.get_visible_units() if not u.kia])
        self.assertNotIn("9, 9", result["summary"])
        self.assertEqual(result["counts"]["visible_enemy_moved"], 1)
        self.assertEqual(result["counts"]["enemy_no_longer_spotted"], 1)
        self.assertIn("no longer spotted", result["summary"])
        # Reading again does not consume the baseline.
        again = D["_turn_start_report"](APP, view)
        self.assertEqual(again["counts"], result["counts"])

    def test_unchanged_snapshots_say_hidden_activity_is_not_inferable(self):
        result = D["_turn_start_report"](APP, self.view)
        self.assertTrue(result["available"])
        self.assertEqual(result["changes"], [])
        self.assertIn("No changes among seat-visible", result["summary"])
        self.assertIn("Hidden activity may still have happened", result["summary"])
        self.assertTrue(all(result["counts"][key] == 0 for key in result["counts"]))


class SituationView:
    view_faction = "allies"
    turn = 2
    phase = 0
    num_turns = 11
    hotseat = True
    prestige = 100

    def __init__(self):
        self._game = types.SimpleNamespace(ar_ord=57)
        self.friendly = make_unit(
            1, "allies", (1, 1), steps=2, max_steps=5, in_supply=False, entrenchment=1
        )
        self.enemy = make_unit(11, "axis", (3, 1), steps=4, max_steps=4)
        self.enemy_hq = types.SimpleNamespace(
            id=51, faction="axis", name_brief="Enemy HQ", uv=(4, 2), cp=9, max_cp=9
        )
        self.own_hq = types.SimpleNamespace(
            id=21, faction="allies", name_brief="First Army", uv=(1, 2), cp=3, max_cp=5
        )
        self.hidden = make_unit(99, "axis", (9, 9), name="HIDDEN_UNIT")
        self.terrain = {
            (1, 1): types.SimpleNamespace(terrain_name="clear", fort=None),
            (2, 1): types.SimpleNamespace(terrain_name="forest", fort=None),
            (3, 1): types.SimpleNamespace(terrain_name="town", fort=2),
            (4, 1): types.SimpleNamespace(terrain_name="water", fort=None),
            (1, 2): types.SimpleNamespace(terrain_name="hills", fort=None),
            (2, 2): types.SimpleNamespace(terrain_name="clear", fort=1),
            (3, 2): types.SimpleNamespace(terrain_name="clear", fort=None),
            (4, 2): types.SimpleNamespace(terrain_name="marsh", fort=None),
        }
        self.owners = {
            (1, 1): "allies", (2, 1): "axis", (3, 1): "axis", (4, 1): None,
            (1, 2): "allies", (2, 2): "allies", (3, 2): "axis", (4, 2): "axis",
        }
        self.objectives = [
            types.SimpleNamespace(
                id=31, name_brief="Town", uv=(3, 1), primary=True, model=types.SimpleNamespace(type="capture"),
                turns=1, captured=False, failed=False, faction="axis", _points_now=0,
            ),
            types.SimpleNamespace(
                id=32, name_brief="Objective", uv=(3, 2), primary=False, model=types.SimpleNamespace(type="capture"),
                turns=1, captured=False, failed=False, faction="allies", _points_now=5,
            ),
        ]

    def get_terrain_data(self):
        return self.terrain

    def get_visible_units(self):
        return [self.friendly, self.enemy]

    def get_visible_hqs(self):
        return [self.own_hq, self.enemy_hq]

    def get_visible_objectives(self):
        return list(self.objectives)

    def get_uv_owner(self, uv):
        return self.owners[uv]

    def get_weather_data(self):
        return {(3, 1): "mud"}

    def get_supply_value(self):
        return 60

    def get_available_trucks_list(self, phase):
        return [3, 2, 1, 0]

    def get_scenario_tag(self):
        return "west_overlord"

    def get_turn_date(self):
        return "Jun 10, 1944"

    def get_movement_view_data(self):
        return {
            (1, 1): types.SimpleNamespace(zoc=True, min_3=False, is_empty=False),
            (3, 2): types.SimpleNamespace(zoc=False, min_3=True, is_empty=True),
        }

    def get_supply_values(self, is_viewer):
        return {
            "hex_icons": {(3, 1): "rail" if not is_viewer else "depot"},
            "uvs": {(3, 1): (2, 1)},
            "uvs_selected": {},
            "out_of_supply": {(4, 2)},
            "out_of_supply_units": {(1, 1): 2},
            "out_of_supply_hqs": {},
            "supply_sources": [],
            "cities": [],
            "bridges": [],
            "possible_hub_positions": {(1, 1)},
            "impossible_hub_positions": set(),
        }


class PlayerWarningTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(D["_TURN_BASELINES"].clear)
        self.addCleanup(D["_SUPPLY_START"].clear)
        view = self.view = SituationView()
        view.phasing_faction = view.view_faction
        view.difficulty = "normal"
        view.own_hq.general = ""
        view.own_hq.moved = False
        view.get_unit = lambda uid: next((u for u in view.get_visible_units() if u.id == uid), None)
        self.unit = view.friendly
        self.unit.supply = 1
        self.unit.sup_st = 3
        self.unit.exp = 1
        self.changes = types.SimpleNamespace(
            ar_type="start_turn", events={},
            units=types.SimpleNamespace(updated=[], removed=[]),
        )
        self.ui = types.SimpleNamespace(
            _game=view._game, view_faction="allies", last_action_changes=self.changes,
        )
        status = {"phase": "agent_turn", "can_act": True, "finished": False}
        ctx = patch.dict(D, {
            "_world": lambda app: types.SimpleNamespace(game_proxy=self.ui),
            "_view": lambda ui, seat: view,
            "get_status": lambda app, seat: status,
        })
        ctx.start()
        self.addCleanup(ctx.stop)

    def test_reserve_and_failed_check_are_one_turn_events_including_after_resupply(self):
        self.unit.supply = 3
        self.changes.events = {"supply_dump_taken": [1, 11], "not_supplied_disruption": [11]}
        digest = D["turn_digest"](APP, "allies")
        self.assertEqual(digest["logistics_alerts"]["reserve_consumed_unit_ids"], [1])
        self.assertEqual(digest["logistics_alerts"]["supply_check_failed_unit_ids"], [])
        alert, = digest["supply_alerts"]
        self.assertEqual(alert["min_turns_out_of_supply"], 0)
        self.assertIn("Currently supplied", alert["message"])
        self.view.turn += 1
        self.unit.supply = 2
        self.changes.events = {"not_supplied_disruption": [1]}
        alert, = D["turn_brief"](APP, "allies")["supply_alerts"]
        self.assertTrue(alert["supply_check_failed"])
        self.assertNotIn("reserve_consumed", alert)
        self.unit.supply = 3
        self.ui.last_action_changes = None
        digest = D["turn_digest"](APP, "allies")
        self.assertEqual(digest["logistics_alerts"]["supply_check_failed_unit_ids"], [1])
        self.assertEqual(digest["supply_alerts"][0]["supply_level"], 3)
        self.view.turn += 1
        self.assertFalse(D["turn_digest"](APP, "allies")["logistics_alerts"]["turn_start_events_available"])

    def test_current_hub_connection_and_command_ceiling_against_previous_turn(self):
        hub = types.SimpleNamespace(id=41, uv=(1, 1), faction="allies", in_supply_now=True)
        enemy = types.SimpleNamespace(id=42, uv=(2, 2), faction="axis", in_supply_now=False)
        self.view.get_visible_supply_hubs = lambda: [hub, enemy]
        hq = self.view.own_hq
        hq.supply = 3
        D["_remember_turn_baseline"](APP, self.view)
        self.view.turn += 1
        hq.cp = 0  # Spending CP alone is not impairment.
        self.assertEqual(D["turn_digest"](APP, "allies")["command_alerts"]["impaired_hqs"], [])
        hub.in_supply_now = False
        self.unit.in_hq_range = False
        hq.max_cp, hq.max_cp_sup, hq.supply = 3, True, 2
        hq.branch_levels = {"logistics": types.SimpleNamespace(suppressed=1)}
        digest = D["turn_digest"](APP, "allies")
        self.assertEqual(digest["logistics_alerts"]["out_of_supply_hubs"], [
            {"hub_id": 41, "uv": [1, 1], "newly_cut_off": True}
        ])
        command = digest["command_alerts"]
        self.assertEqual(command["newly_outside_hq_range_unit_ids"], [1])
        warning, = command["impaired_hqs"]
        self.assertEqual(warning["reasons"], [
            "out_of_supply", "cp_limit_suppressed", "cp_limit_dropped", "branches_suppressed",
        ])
        self.assertEqual(warning["suppressed_branches"], {"logistics": 1})
        self.assertEqual((warning["previous_max"], warning["command_points_max"]), (5, 3))
        self.assertIn("command_warning", D["get_unit"](APP, "allies", 1)["unit"])
        self.assertEqual(digest["end_turn_check"]["issues"]["cut_off_hub_ids"], [41])
        self.assertEqual(digest["end_turn_check"]["issues"]["impaired_hq_ids"], [21])
        hub.in_supply_now = True
        self.unit.in_hq_range = True
        brief = D["turn_brief"](APP, "allies")
        self.assertFalse(brief["command_alerts"]["outside_hq_range_unit_ids"])
        self.assertNotIn("cut_off_hub_ids", brief["end_turn_check"]["issues"])

    def test_end_turn_check_uses_legal_friendly_arrivals_and_fresh_state(self):
        def entry(uid, allowed=True, faction="allies"):
            return types.SimpleNamespace(
                unit=types.SimpleNamespace(id=uid, faction=faction), allow=allowed, delay=0,
            )

        self.view.enroute_units_all_turns = lambda own: (
            [entry(5), entry(6), entry(7, False)] if own else [entry(88, True, "axis")]
        )
        self.view.enroute_hqs_all_turns = lambda own: [types.SimpleNamespace(
            hq=types.SimpleNamespace(id=51, faction="allies"), allow=True, delay=0,
        )] if own else []
        self.view.enroute_unit_positions = lambda uid: [(2, 2)] if uid == 5 else [(3, 1)]
        self.view.enroute_hq_positions = lambda uid: [(2, 2)]
        self.view.get_ct_supply_hubs_out_of_supply = lambda: 2
        self.unit.supply = 0
        check = D["turn_brief"](APP, "allies")["end_turn_check"]
        self.assertTrue(check["read_only"] and check["arrivals_checked"])
        self.assertEqual(check["issues"], {
            "deployable_units": [5], "deployable_hqs": [51], "no_arrival_position_units": [6],
            "next_miss_attrition_unit_ids": [1], "cut_off_hub_count": 2,
        })
        self.assertFalse(D["_TURN_BASELINES"])
        with patch.object(self.view, "enroute_unit_positions", side_effect=RuntimeError):
            incomplete = D["turn_brief"](APP, "allies")["end_turn_check"]
            self.assertFalse(incomplete["arrivals_checked"])
            self.assertNotIn("no_arrival_position_units", incomplete["issues"])
        self.view._game.ar_ord += 1
        self.view.enroute_units_all_turns = lambda own: []
        self.unit.supply = 3
        refreshed = D["turn_digest"](APP, "allies")["end_turn_check"]
        self.assertNotEqual(check["revision"], refreshed["revision"])
        self.assertEqual(refreshed["issues"], {"deployable_hqs": [51], "cut_off_hub_count": 2})

    def test_combat_receipt_separates_kia_stragglers_suppression_and_hq_range(self):
        if str(ROOT) not in sys.path:
            sys.path.insert(0, str(ROOT))
        from uoc2_mcp.planner import summarize_plan_step

        self.unit.act_st, self.unit.sup_st, self.unit.max_st = 1, 3, 6
        self.unit.specs = [types.SimpleNamespace(active=False), types.SimpleNamespace(active=True)]
        strength = D["turn_digest"](APP, "allies")["attention"]["low_strength"][0]["strength"]
        self.assertEqual(strength, {
            "active": 1, "suppressed": 3, "understrength": 2,
            "specialists_active": 1, "specialists_suppressed": 1,
        })

        def play(_):
            self.unit.in_hq_range = False
            return types.SimpleNamespace(
                ar_type="combat", att_id=1, dfe_id=11, att_killed=3, att_stragglers=1,
                att_suppressed=1, dfe_killed=0, dfe_suppressed=2,
            ), types.SimpleNamespace(events={})

        ctrl = types.SimpleNamespace(game_proxy=self.ui, play_game_action=play)
        receipt = D["_execute_and_summarise"](APP, ctrl, self.view, None)
        for row in (receipt, D["_build_slim_receipt"](receipt, "a"), summarize_plan_step(receipt, "allies")):
            self.assertEqual(row["left_hq_range_unit_ids"], [1])
            self.assertEqual(row["combat_losses"]["attacker"], {
                "unit_id": 1, "steps_removed": 3, "kia": 2, "stragglers": 1, "temporarily_suppressed": 1,
            })
            self.assertEqual(row["combat_losses"]["defender"]["kia"], 0)
        self.assertIsNone(D["_combat_losses"]({"killed": 1})["target"]["kia"])

    def test_start_receipt_excludes_combat_and_counts_specialists_across_reads(self):
        old = make_unit(1, "allies", (1, 1), steps=3, suppressed=2)
        old.supply = 2
        old.specs = [types.SimpleNamespace(active=True)]
        self.unit.specs = [types.SimpleNamespace(active=False)]
        self.changes.units.updated = [types.SimpleNamespace(orig=old, new=self.unit)]
        digest = D["turn_digest"](APP, "allies")
        alert, = digest["supply_alerts"]
        self.assertEqual(alert["newly_suppressed_by_supply"], 2)
        self.assertEqual(alert["min_turns_out_of_supply"], 2)
        self.assertIn("No AP", alert["message"])
        self.assertFalse(digest["since_last_turn"]["available"])
        self.ui.last_action_changes = None
        self.view._game.ar_ord += 1
        self.assertEqual(D["turn_brief"](APP, "allies")["supply_alerts"], [alert])
        guidance = D["unit_guidance"](APP, "allies", 1)
        self.assertEqual(guidance["unit"]["supply_warning"]["newly_suppressed_by_supply"], 2)
        self.view.turn += 1
        self.assertIsNone(D["_supply_warning"](self.view, self.unit)["newly_suppressed_by_supply"])

    def test_no_receipt_never_blames_existing_suppression_on_supply(self):
        for exp, cap in enumerate([3, 2, 1, 1]):
            self.unit.exp = exp
            warning = D["get_unit"](APP, "allies", 1)["unit"]["supply_warning"]
            self.assertIsNone(warning["newly_suppressed_by_supply"])
            self.assertEqual(warning["suppression_limit"], cap)
        self.unit.supply = 2
        self.assertIn("No recovery", D["_supply_warning"](self.view, self.unit)["message"])
        self.unit.supply = 3  # Emergency resupply, in_supply_standard still false.
        self.assertEqual(D["turn_digest"](APP, "allies")["supply_alerts"], [])

    def test_third_turn_suppression_then_partial_attrition(self):
        old = make_unit(1, "allies", (1, 1), steps=2, suppressed=3)
        old.supply = 1
        self.unit.supply, self.unit.act_st, self.unit.sup_st = 0, 0, 5
        self.changes.units.updated = [types.SimpleNamespace(orig=old, new=self.unit)]
        digest = D["turn_digest"](APP, "allies")
        alert, = digest["supply_alerts"]
        self.assertEqual(alert["newly_suppressed_by_supply"], 2)
        self.assertEqual(alert["min_turns_out_of_supply"], 3)
        self.assertNotIn("lost_to_supply", alert)
        self.assertIn("stragglers", digest["headline"])
        self.view.turn += 1
        old.supply, old.act_st, old.sup_st = 0, 0, 5
        self.unit.sup_st = 2
        self.changes.events = {"shredded_unit": [1]}
        alert, = D["turn_digest"](APP, "allies")["supply_alerts"]
        self.assertEqual(alert["lost_to_supply"], 3)
        self.assertEqual(alert["newly_suppressed_by_supply"], 0)
        self.assertEqual(alert["min_turns_out_of_supply"], 4)
        self.assertNotIn("supply_loss", alert)

    def test_supply_removal_report_and_direct_queries(self):
        self.unit.supply, self.unit.act_st, self.unit.sup_st = 0, 0, 2
        D["_remember_turn_baseline"](APP, self.view)
        self.view.turn += 1
        self.view.get_visible_units = lambda: [self.view.enemy]
        self.changes.units.removed = [self.unit, self.view.hidden]
        self.changes.events = {"shredded_unit": [1, 99], "kia_by_supply": ["unit-1"]}
        digest = D["turn_digest"](APP, "allies")
        alert, = digest["supply_alerts"]
        self.assertEqual(alert["lost_to_supply"], 2)
        self.assertEqual(alert["supply_loss"], "confirmed")
        self.assertNotIn("HIDDEN_UNIT", json.dumps(digest))
        change, = digest["since_last_turn"]["changes"]
        self.assertEqual(change["kind"], "friendly_unit_missing_from_view")
        self.assertEqual(change["supply_loss"], "confirmed")
        self.assertEqual(D["_situation_from_view"](APP, self.view)["alerts"]["supply_losses"], [alert])
        for name in ("get_unit", "get_unit_options", "unit_guidance"):
            with self.assertRaises(D["DomainError"]) as exc:
                D[name](APP, "allies", 1)
            self.assertEqual(exc.exception.code, "unit_not_found")
            self.assertEqual(exc.exception.details["supply_alert"], alert)
        with self.assertRaises(D["DomainError"]) as exc:
            D["get_unit"](APP, "allies", 99)
        self.assertEqual(exc.exception.details, {})

    def test_missing_counter_uses_own_attrition_id_and_kia_notice_only(self):
        self.unit.supply = 0
        D["_remember_turn_baseline"](APP, self.view)
        self.view.turn += 1
        self.view.get_visible_units = lambda: []
        self.changes.events = {"shredded_unit": [1, 11], "kia_by_supply": ["unit-1"]}
        alert, = D["turn_digest"](APP, "allies")["supply_alerts"]
        self.assertEqual(alert["unit_id"], 1)
        self.assertEqual(alert["supply_loss"], "confirmed")
        self.assertIsNone(alert["lost_to_supply"])

    def test_no_supply_event_does_not_mislabel_combat_loss(self):
        self.unit.supply = 0
        D["_remember_turn_baseline"](APP, self.view)
        self.view.turn += 1
        self.view.get_visible_units = lambda: []
        self.assertEqual(D["turn_digest"](APP, "allies")["supply_alerts"], [])

    def test_unconfirmed_disappearance_and_fog_boundaries(self):
        self.unit.supply = self.view.enemy.supply = 0
        D["_remember_turn_baseline"](APP, self.view)
        self.view.turn += 1
        self.view.get_visible_units = lambda: []
        self.ui.view_faction = "axis"
        self.changes.units.removed = [self.unit]
        self.changes.events = {"shredded_unit": [1]}
        digest = D["turn_digest"](APP, "allies")
        alert, = digest["supply_alerts"]
        self.assertEqual(alert["supply_loss"], "possible")
        self.assertNotIn("lost_to_supply", alert)
        enemy = digest["since_last_turn"]["changes"][1]
        self.assertEqual(enemy["kind"], "enemy_no_longer_spotted")
        self.assertNotIn("supply_loss", enemy)
        self.assertNotIn("supply_level", enemy["last_known"])
        self.view.turn += 1
        self.assertFalse(D["turn_digest"](APP, "allies")["supply_alerts"])


class InfoParitySituationView(SituationView):
    def __init__(self):
        super().__init__()
        self.objectives[0].name_full = "Town full name"
        self.objectives[0].description = "Take the town"
        self.objectives[0].reward = {"prestige": 5}
        self.objectives[0]._total_score = 50
        self.objectives[0].earned = 0

    def get_visible_supply_hubs(self):
        return [types.SimpleNamespace(
            id=71, uv=(1, 2), faction="allies", name_brief="Depot One",
        )]

    def get_visible_supply_sources(self, phase):
        return [types.SimpleNamespace(
            id=72, uv=(2, 1), faction="allies", name_brief="Source One",
        )]

    def get_airports_data(self):
        return {"airports": [{"uv": [2, 2]}]}

    def get_intel_markers(self, sort_by_next_unit=False):
        return [(3, 2)]

    def get_ct_supply_hubs_out_of_supply(self):
        return [71]


class SituationViewTests(unittest.TestCase):
    def setUp(self):
        self.view = SituationView()

    def test_cherbourg_capture_and_retake_use_live_owner(self):
        view = self.view
        obj = view.objectives[0]
        obj.player_faction = "allies"
        obj.captured = True
        view.turn_seq = ("allies", "axis")
        for phase, expected in ((0, "allies"), (1, "axis"), (255, None)):
            view.owners[obj.uv] = phase
            result = D["_situation_from_view"](APP, view)
            town = next(h for h in result["notable_hexes"] if tuple(h["uv"]) == obj.uv)
            self.assertEqual(town.get("owner_faction"), expected)
            self.assertEqual(town["objectives"][0]["controlled_by"], expected)
            self.assertEqual(D["_objective_controller"](view, obj), expected)
            self.assertEqual(D["_objective_observation"](APP, view, obj)["controlled_by"], expected)
            self.assertTrue(town["objectives"][0]["captured"])
            self.assertEqual(town["objectives"][0]["for_faction"], "allies")
            self.assertEqual(obj.faction, "axis")

    def test_objective_with_no_known_hex_does_not_invent_control(self):
        obj = self.view.objectives[0]
        for obj.uv in (None, (999, 999), (-1, -1)):
            self.assertIsNone(D["_objective_controller"](self.view, obj))

    def test_three_layers_and_structured_notable_hexes(self):
        result = D["_situation_from_view"](APP, self.view)
        self.assertTrue(result["read_only"])
        self.assertEqual(result["scope"]["bbox"], [1, 1, 4, 2])
        self.assertEqual(result["scope"]["rows"], 2)
        self.assertEqual(result["scope"]["hexes"], 8)
        rows = {row["v"]: row for row in result["map_layers"]}
        self.assertEqual(rows[1], {
            "v": 1, "terrain": ".T#~", "control": "+--.", "forces": "F.E.",
            "roads": "....", "rail": "....", "rivers": "....", "bridges": "....",
            "forts": "..2.", "weather": "..M.", "facilities": "....",
        })
        self.assertEqual(rows[2], {
            "v": 2, "terrain": "^..%", "control": "++--", "forces": "F.*E",
            "roads": "....", "rail": "....", "rivers": "....", "bridges": "....",
            "forts": ".1..", "weather": "....", "facilities": "....",
        })
        self.assertFalse(any(result["transport"]["available"].values()))
        self.assertEqual(result["transport"]["counts"], {
            "roads": 0, "rail": 0, "rivers": 0, "functional_bridges": 0,
        })
        self.assertEqual(result["totals"], {
            "friendly_units": 1, "visible_enemy_units": 1,
            "friendly_hqs": 1, "visible_enemy_hqs": 1, "visible_objectives": 2,
            "visible_stragglers": 0,
        })
        self.assertEqual(result["alerts"]["own_out_of_supply_unit_ids"], [1])
        self.assertEqual(result["alerts"]["own_low_strength_units"], [{
            "id": 1, "steps": 2, "steps_max": 5,
            "strength": {"active": 2, "suppressed": 0, "understrength": 3,
                         "specialists_active": 0, "specialists_suppressed": 0},
        }])
        self.assertEqual(result["topbar"]["theater_supply_percent"], 60)
        notable = {tuple(entry["uv"]): entry for entry in result["notable_hexes"]}
        self.assertIn((1, 1), notable)
        own = notable[(1, 1)]["friendly_units"][0]
        self.assertEqual((own["id"], own["side"], own["steps"], own["low_strength"]), (1, "friendly", 2, True))
        town = notable[(3, 1)]
        self.assertEqual(town["terrain"], "town")
        self.assertEqual(town["owner"], "axis")
        self.assertEqual(town["fort"], 2)
        self.assertEqual(town["weather"], "mud")
        self.assertEqual(town["visible_enemy_units"][0]["id"], 11)
        self.assertEqual(town["objectives"][0]["name"], "name:Town")
        self.assertEqual(town["objectives"][0]["controlled_by"], "axis")
        self.assertIn((3, 2), notable)
        self.assertNotIn("friendly_units", notable[(3, 2)])
        self.assertEqual(notable[(3, 2)]["objectives"][0]["id"], 32)
        own_hq = notable[(1, 2)]["friendly_hqs"][0]
        self.assertEqual(own_hq["command_points"], 3)
        enemy_hq = notable[(4, 2)]["visible_enemy_hqs"][0]
        self.assertEqual(enemy_hq["id"], 51)
        self.assertNotIn("command_points", enemy_hq)
        # A hidden enemy on another hex is never serialized.
        serialized = json.dumps(result, ensure_ascii=False)
        self.assertNotIn("HIDDEN_UNIT", serialized)
        self.assertNotIn('"id": 99', serialized)
        self.assertEqual(len(notable), 5)
        for row in rows.values():
            self.assertEqual(len(row["terrain"]), 4)
            self.assertEqual(len(row["control"]), 4)
            self.assertEqual(len(row["forces"]), 4)
            self.assertEqual(len(row["roads"]), 4)
            self.assertEqual(len(row["rail"]), 4)
            self.assertEqual(len(row["rivers"]), 4)
            self.assertEqual(len(row["bridges"]), 4)

    def test_bbox_slices_the_layers_and_notable_hexes(self):
        result = D["_situation_from_view"](APP, self.view, [2, 1, 3, 1])
        self.assertEqual(result["scope"]["bbox"], [2, 1, 3, 1])
        self.assertEqual(result["scope"]["rows"], 1)
        self.assertEqual(result["scope"]["hexes"], 2)
        self.assertEqual(result["map_layers"], [{
            "v": 1, "terrain": "T#", "control": "--", "forces": ".E",
            "roads": "..", "rail": "..", "rivers": "..", "bridges": "..",
            "forts": ".2", "weather": ".M", "facilities": "..",
        }])
        self.assertEqual([entry["uv"] for entry in result["notable_hexes"]], [[3, 1]])
        # Global totals/alerts remain about this seat's whole visible force.
        self.assertEqual(result["totals"]["friendly_units"], 1)
        self.assertEqual(result["alerts"]["own_out_of_supply_unit_ids"], [1])
        with self.assertRaises(D["DomainError"]) as caught:
            D["_situation_from_view"](APP, self.view, [4, 1, 1, 2])
        self.assertEqual(caught.exception.code, "invalid_argument")

    def test_situation_tool_is_read_only_and_available_at_finished(self):
        status = {
            "phase": "finished", "can_act": False, "finished": True,
            "owner": "none", "in_game": True, "turn": 2,
        }
        ctrl = types.SimpleNamespace(game_proxy=object())
        replacements = {
            "_require_agent_turn": lambda app, seat, allow_finished=False: (ctrl, self.view),
            "get_status": lambda app, seat: status,
        }
        with patch.dict(D, replacements):
            result = D["get_situation"](APP, "allies")
        self.assertTrue(result["read_only"])
        self.assertTrue(result["finished"])
        self.assertEqual(result["phase"], "finished")
        self.assertFalse(result["can_act"])
        self.assertEqual(result["revision"], "2:0:57")
        self.assertEqual(result["legend"]["forces"]["E"], "currently visible enemy unit(s) and/or HQ present")
        self.assertEqual(result["legend"]["terrain"]["T"], "forest or woods")
        self.assertIn(" ", result["legend"]["control"])

    def test_terrain_symbols_cover_native_style_names(self):
        self.assertEqual(D["_terrain_symbol"]("clear_terrain"), ".")
        self.assertEqual(D["_terrain_symbol"]("dense_forest"), "T")
        self.assertEqual(D["_terrain_symbol"]("urban_area"), "#")
        self.assertEqual(D["_terrain_symbol"]("mountain_terrain"), "^")
        self.assertEqual(D["_terrain_symbol"]("marsh_land"), "%")
        self.assertEqual(D["_terrain_symbol"]("sea_water"), "~")
        self.assertEqual(D["_terrain_symbol"]("something_else"), "?")

    def test_native_numeric_owner_phase_is_decoded_for_control_layer(self):
        view = SituationView()
        view.viewer_id = 0
        view.turn_seq = ("allies", "axis")
        numeric = {"allies": 0, "axis": 1}
        view.owners = {
            uv: numeric.get(owner) if owner is not None else None
            for uv, owner in view.owners.items()
        }
        result = D["_situation_from_view"](APP, view)
        rows = {row["v"]: row for row in result["map_layers"]}
        # Native Game.own stores integer phase indices. Previously every
        # controlled hex became "-" because str(0) != "allies".
        self.assertEqual(rows[1]["control"], "+--.")
        self.assertEqual(rows[2]["control"], "++--")
        notable = {tuple(entry["uv"]): entry for entry in result["notable_hexes"]}
        self.assertEqual((notable[(3, 1)]["owner"], notable[(3, 1)]["owner_faction"]), (1, "axis"))
        self.assertEqual((notable[(1, 1)]["owner"], notable[(1, 1)]["owner_faction"]), (0, "allies"))


class InfoParityTests(unittest.TestCase):
    def setUp(self):
        self.view = InfoParitySituationView()

    def test_full_map_forts_weather_facilities_and_native_messages(self):
        message = types.SimpleNamespace(
            kwargs={"text": "Supply restored", "icon": "depot", "unit_id": 1, "large": {"skip": True}},
            msg_type="info",
            msg_id="m1",
        )
        app = types.SimpleNamespace(
            locale=APP.locale,
            ctrl=types.SimpleNamespace(world_ctrl=types.SimpleNamespace(
                msg_ctrl=types.SimpleNamespace(messages=[message])
            )),
        )
        result = D["_situation_from_view"](app, self.view)
        rows = {row["v"]: row for row in result["map_layers"]}
        self.assertEqual(rows[1]["forts"], "..2.")
        self.assertEqual(rows[1]["weather"], "..M.")
        self.assertEqual(rows[1]["facilities"], ".S..")
        self.assertEqual(rows[2]["forts"], ".1..")
        self.assertEqual(rows[2]["weather"], "....")
        self.assertEqual(rows[2]["facilities"], "HAI.")
        self.assertEqual(result["forts"], [
            {"uv": [3, 1], "fort": 2}, {"uv": [2, 2], "fort": 1},
        ])
        self.assertEqual(result["weather"], [{"uv": [3, 1], "weather": "mud"}])
        facilities = result["facilities"]
        self.assertEqual(facilities["errors"], {})
        self.assertEqual(facilities["supply_hubs"][0]["name_brief_text"], "name:Depot One")
        self.assertEqual(facilities["supply_sources"][0]["name_brief_text"], "name:Source One")
        self.assertEqual(facilities["intel_markers"], [[3, 2]])
        self.assertEqual(facilities["out_of_supply_hubs"], [71])
        self.assertEqual(result["legend"]["forts"]["2"], "native fortification level 2 touches this hex")
        self.assertEqual(result["legend"]["weather"]["M"], "mud")
        self.assertEqual(result["legend"]["facilities"]["H"], "visible supply hub")
        messages = result["ui_messages"]
        self.assertTrue(messages["available"])
        self.assertEqual(messages["count"], 1)
        item = messages["items"][0]
        self.assertEqual((item["text"], item["msg_type"], item["msg_id"]), ("Supply restored", "info", "m1"))
        self.assertEqual(item["metadata"], {"icon": "depot", "unit_id": 1})
        self.assertNotIn("large", item["metadata"])
        self.assertIn("not retained", messages["note"])
        no_messages = D["_native_ui_messages"](APP)
        self.assertFalse(no_messages["available"])
        self.assertEqual(no_messages["items"], [])

    def test_counters_have_full_unit_hq_and_objective_details(self):
        friendly = self.view.friendly
        friendly.attack, friendly.defense, friendly.exp, friendly.xp = 11, 7, 3, 120
        friendly.ap, friendly.supply, friendly.mp = 2, 4, 3
        friendly.specs = [types.SimpleNamespace(
            type="engineers", name_brief="Eng", name_full="Engineers full",
            nationality="us", idx=0, active=True, attack=1, defense=2, armor=0,
            artillery=0, flags=[], captured=False,
        )]
        result = D["_situation_from_view"](APP, self.view)
        notable = {tuple(entry["uv"]): entry for entry in result["notable_hexes"]}
        unit = notable[(1, 1)]["friendly_units"][0]
        for field in ("attack", "defense", "armor", "armor_defense", "movement_type",
                      "movement_remaining", "movement_max", "experience_level", "xp",
                      "action_points", "max_specialists", "loss_queue", "losses",
                      "retreated", "equipment_quality"):
            self.assertIn(field, unit)
        self.assertEqual((unit["attack"], unit["defense"], unit["xp"]), (11, 7, 120))
        self.assertEqual(unit["specialists"][0]["name"], "name:Eng")
        self.assertTrue(unit["specialists"][0]["active"])
        for flag in ("out_of_supply", "low_strength", "entrenched", "specialists_active"):
            self.assertIn(flag, unit["status_flags"])
        objective = notable[(3, 1)]["objectives"][0]
        for field in ("full_name", "description", "model", "reward",
                      "total_score", "earned", "turns_required", "points_now"):
            self.assertIn(field, objective)
        self.assertEqual(objective["reward"], {"prestige": 5})
        self.assertEqual(objective["total_score"], 50)
        self.assertEqual(objective["full_name"], "name:Town full name")
        self.assertEqual(objective["description"], "name:Take the town")
        hq = notable[(1, 2)]["friendly_hqs"][0]
        self.assertEqual(hq["id"], 21)
        self.assertEqual(hq["command_points"], 3)

    def test_optional_overlays_are_bounded_to_explicit_request(self):
        default = D["_situation_from_view"](APP, self.view)
        self.assertEqual(default["overlays"], {"requested": []})
        explicit = D["_situation_from_view"](APP, self.view, overlays=["movement", "supply"])
        self.assertEqual(explicit["overlays"]["requested"], ["movement", "supply"])
        self.assertEqual(explicit["overlays"]["movement"]["zoc_uvs"], [[1, 1]])
        self.assertEqual(explicit["overlays"]["movement"]["min_3_uvs"], [[3, 2]])
        self.assertEqual(explicit["overlays"]["own_supply_view"]["hex_icons"], [
            {"uv": [3, 1], "value": "depot"},
        ])
        enemy = explicit["overlays"]["enemy_supply_view"]
        self.assertEqual(enemy["hex_icons"], [{"uv": [3, 1], "value": "rail"}])
        self.assertEqual(enemy["out_of_supply"], [[4, 2]])
        self.assertNotIn("errors", explicit["overlays"])
        with self.assertRaises(D["DomainError"]) as caught:
            D["_situation_from_view"](APP, self.view, overlays=["teleport"])
        self.assertEqual(caught.exception.code, "invalid_argument")

    def test_weather_and_fort_symbols_handle_native_style_values(self):
        self.assertEqual(D["_weather_symbol"](None), ".")
        self.assertEqual(D["_weather_symbol"]("clear"), ".")
        self.assertEqual(D["_weather_symbol"]("mud"), "M")
        self.assertEqual(D["_weather_symbol"]("heavy_snow"), "S")
        self.assertEqual(D["_weather_symbol"]("rainfall"), "R")
        self.assertEqual(D["_weather_symbol"]("sandstorm"), "!")
        self.assertEqual(D["_weather_symbol"]("monsoon"), "M")
        self.assertEqual(D["_fort_symbol"](None), ".")
        self.assertEqual(D["_fort_symbol"](0), ".")
        self.assertEqual(D["_fort_symbol"](2), "2")
        self.assertEqual(D["_fort_symbol"](True), "F")


class NetworkBackend:
    def __init__(self):
        self.roads = {(1, 1, 0), (1, 1, 1), (2, 1, 2)}
        self.rail = {(3, 1, 0), (4, 1, 3)}
        self.rivers = {(1, 2, 1): 1, (2, 2, 0): 2}
        self.neighbours = {
            (1, 1, 0): (1, 2), (1, 1, 1): (2, 1), (2, 1, 2): (2, 2),
            (3, 1, 0): (4, 1), (4, 1, 3): (4, 2),
            (1, 2, 1): (1, 1), (2, 2, 0): (3, 2),
        }

    def is_road_between(self, uvt):
        return tuple(uvt) in self.roads

    def is_rail_between(self, uvt):
        return tuple(uvt) in self.rail

    def river_type_between(self, uvt):
        return self.rivers.get(tuple(uvt), 0)

    def uvt_to_neighbours(self, uvt):
        uvt = tuple(uvt)
        return ((uvt[0], uvt[1]), self.neighbours.get(uvt, (uvt[0], uvt[1])))


class NetworkSituationView(SituationView):
    def __init__(self):
        super().__init__()
        self._gamelike = NetworkBackend()

    def get_functional_bridges_uvts(self):
        return [(2, 2, 0)]


class TransportLayerTests(unittest.TestCase):
    def setUp(self):
        self.view = NetworkSituationView()

    def test_road_rail_river_and_bridge_layers_come_from_native_edges(self):
        result = D["_situation_from_view"](APP, self.view)
        rows = {row["v"]: row for row in result["map_layers"]}
        self.assertEqual(rows[1]["roads"], "==..")
        self.assertEqual(rows[2]["roads"], "==..")
        self.assertEqual(rows[1]["rail"], "..RR")
        self.assertEqual(rows[2]["rail"], "...R")
        self.assertEqual(rows[1]["rivers"], "~...")
        self.assertEqual(rows[2]["rivers"], "~~~.")
        self.assertEqual(rows[1]["bridges"], "....")
        self.assertEqual(rows[2]["bridges"], ".BB.")
        transport = result["transport"]
        self.assertEqual(transport["available"], {
            "roads": True, "rail": True, "rivers": True, "bridges": True,
        })
        self.assertEqual(transport["counts"], {
            "roads": 3, "rail": 2, "rivers": 2, "functional_bridges": 1,
        })
        roads = {tuple(edge["uvt"]): edge for edge in transport["roads"]}
        self.assertEqual(roads[(1, 1, 0)]["from"], [1, 1])
        self.assertEqual(roads[(1, 1, 0)]["to"], [1, 2])
        self.assertEqual(roads[(1, 1, 1)]["to"], [2, 1])
        self.assertEqual(roads[(2, 1, 2)]["to"], [2, 2])
        rail = {tuple(edge["uvt"]): edge for edge in transport["rail"]}
        self.assertEqual((rail[(3, 1, 0)]["to"], rail[(4, 1, 3)]["to"]), ([4, 1], [4, 2]))
        rivers = {tuple(edge["uvt"]): edge for edge in transport["rivers"]}
        self.assertEqual(rivers[(1, 2, 1)]["kind"], "minor")
        self.assertEqual(rivers[(2, 2, 0)]["kind"], "major")
        self.assertEqual(rivers[(2, 2, 0)]["to"], [3, 2])
        bridge = transport["functional_bridges"][0]
        self.assertEqual((bridge["from"], bridge["to"], bridge["direction"]), ([2, 2], [3, 2], 0))
        self.assertEqual(result["legend"]["transport"]["rail"]["R"], "at least one native rail side touches this hex")
        self.assertIn("from/to/direction/kind", result["legend"]["transport"]["edge_details"])

    def test_bbox_keeps_only_touching_edges_and_marks_both_endpoints(self):
        result = D["_situation_from_view"](APP, self.view, [3, 1, 4, 1])
        self.assertEqual(result["map_layers"], [{
            "v": 1, "terrain": "#~", "control": "-.", "forces": "E.",
            "roads": "..", "rail": "RR", "rivers": "..", "bridges": "..",
            "forts": "2.", "weather": "M.", "facilities": "..",
        }])
        transport = result["transport"]
        self.assertEqual(
            [tuple(edge["uvt"]) for edge in transport["rail"]],
            [(3, 1, 0), (4, 1, 3)],
        )
        self.assertEqual(transport["rail"][0]["to"], [4, 1])
        self.assertEqual(transport["roads"], [])
        self.assertEqual(transport["rivers"], [])
        self.assertEqual(transport["counts"], {
            "roads": 0, "rail": 2, "rivers": 0, "functional_bridges": 0,
        })

    def test_traffic_helper_fallback_distinguishes_rail_from_roads(self):
        class TrafficOnlyBackend:
            def get_traffic_between(self, uvt):
                if tuple(uvt) == (1, 1, 0):
                    return 1
                if tuple(uvt) == (1, 1, 1):
                    return 2
                return 0

            def uvt_to_neighbours(self, uvt):
                uvt = tuple(uvt)
                return ((uvt[0], uvt[1]), (1, 2) if uvt[2] == 0 else (2, 1))

        view = types.SimpleNamespace(
            get_terrain_data=lambda: {(1, 1): types.SimpleNamespace(), (1, 2): types.SimpleNamespace(), (2, 1): types.SimpleNamespace()},
            _gamelike=TrafficOnlyBackend(),
        )
        result = D["_collect_transport"](view)
        self.assertTrue(result["available"]["roads"])
        self.assertTrue(result["available"]["rail"])
        self.assertFalse(result["available"]["rivers"])
        self.assertEqual(len(result["rail"]), 1)
        self.assertEqual(len(result["roads"]), 1)
        self.assertEqual(result["rail"][0]["to"], [1, 2])
        self.assertEqual(result["roads"][0]["to"], [2, 1])
        self.assertFalse(result["available"]["bridges"])

    def test_live_proxy_shape_finds_vector_map_and_resolves_neighbours(self):
        class VectorMapOnlyView(SituationView):
            def __init__(self):
                super().__init__()
                # Real GameProxy exposes the native edge methods through its
                # VectorMapRead attribute, not through _gamelike/_game.
                self.vector_map = NetworkBackend()

            def get_functional_bridges_uvts(self):
                return [(2, 2, 0)]

        transport = D["_collect_transport"](VectorMapOnlyView())
        self.assertEqual(
            transport["available"],
            {"roads": True, "rail": True, "rivers": True, "bridges": True},
        )
        self.assertEqual(
            [len(transport[key]) for key in ("roads", "rail", "rivers", "functional_bridges")],
            [3, 2, 2, 1],
        )
        self.assertTrue(all(edge["to"] is not None for key in ("roads", "rail", "rivers", "functional_bridges") for edge in transport[key]))
        self.assertEqual(transport["functional_bridges"][0]["to"], [3, 2])
        river = next(edge for edge in transport["rivers"] if tuple(edge["uvt"]) == (2, 2, 0))
        self.assertEqual((river["kind"], river["to"]), ("major", [3, 2]))

    def test_rich_map_includes_scoped_native_transport_and_decoded_owner(self):
        view = NetworkSituationView()
        view.viewer_id = 0
        view.turn_seq = ("allies", "axis")
        view.owners = {
            uv: {"allies": 0, "axis": 1}.get(owner) if owner is not None else None
            for uv, owner in view.owners.items()
        }
        with patch.dict(D, {"_require_agent_turn": lambda app, seat, allow_finished=False: (None, view)}):
            full = D["get_map"](APP, "allies", rich=True)
            scoped = D["get_map"](APP, "allies", [3, 1, 4, 1], rich=True)
            plain = D["get_map"](APP, "allies", [3, 1, 4, 1])
        self.assertNotIn("transport", plain)
        self.assertEqual(
            full["transport"]["counts"],
            {"roads": 3, "rail": 2, "rivers": 2, "functional_bridges": 1},
        )
        self.assertTrue(all(full["transport"]["available"].values()))
        self.assertEqual(
            scoped["transport"]["counts"],
            {"roads": 0, "rail": 2, "rivers": 0, "functional_bridges": 0},
        )
        self.assertEqual([tuple(edge["uvt"]) for edge in scoped["transport"]["rail"]], [(3, 1, 0), (4, 1, 3)])
        self.assertEqual(scoped["tiles"][0]["owner"], 1)
        self.assertEqual(scoped["tiles"][0]["owner_faction"], "axis")
        self.assertNotIn("owner_faction", scoped["tiles"][1])  # neutral None


class RoutingTests(unittest.TestCase):
    def test_bridge_dispatch_routes_situation_with_bbox(self):
        app = object()
        fake_domain = types.SimpleNamespace(
            get_situation=lambda app_arg, seat, bbox, overlays=None, *, delta=False, since_view_token=None: {
                "seat": seat, "bbox": bbox, "overlays": overlays, "same_app": app_arg is app,
                "delta": delta, "since": since_view_token,
            }
        )
        with patch.object(BRIDGE, "_game_app", return_value=app), patch.object(
            BRIDGE, "_domain", return_value=fake_domain
        ):
            result = BRIDGE._dispatch(
                "get_situation", {"seat": "allies", "bbox": [1, 2, 3, 4]}
            )
        self.assertEqual(
            result, {"seat": "allies", "bbox": [1, 2, 3, 4], "overlays": None, "same_app": True, "delta": False, "since": None}
        )
        with patch.object(BRIDGE, "_game_app", return_value=app), patch.object(
            BRIDGE, "_domain", return_value=fake_domain
        ):
            with_overlays = BRIDGE._dispatch(
                "get_situation",
                {"seat": "allies", "overlays": ["movement", "supply"]},
            )
        self.assertEqual(with_overlays["overlays"], ["movement", "supply"])

    def test_bridge_dispatch_forwards_option_filters_and_paging_before_calling_domain(self):
        app = object()
        hq_calls = []
        strategic_calls = []

        def get_hq_options(app_arg, seat, hq_id, **kwargs):
            hq_calls.append((app_arg is app, seat, hq_id, kwargs))
            return {"options": []}

        def get_strategic_options(app_arg, seat, **kwargs):
            strategic_calls.append((app_arg is app, seat, kwargs))
            return {"options": {}}

        fake_domain = types.SimpleNamespace(
            get_hq_options=get_hq_options,
            get_strategic_options=get_strategic_options,
        )
        with patch.object(BRIDGE, "_game_app", return_value=app), patch.object(
            BRIDGE, "_domain", return_value=fake_domain
        ), patch.object(BRIDGE, "_event_scope", lambda _app: None), patch.object(
            BRIDGE, "_EVENT_SEQ", 0
        ):
            BRIDGE._dispatch(
                "get_hq_options",
                {"seat": "allies", "hq_id": "21", "kind": "no_retreat", "offset": 2, "limit": 3},
            )
            BRIDGE._dispatch(
                "get_strategic_options",
                {
                    "seat": "allies",
                    "kind": "air_attack",
                    "group": "theater_assets",
                    "offset": 4,
                    "limit": 5,
                },
            )
        self.assertEqual(
            hq_calls[0],
            (True, "allies", 21, {"kind": "no_retreat", "offset": 2, "limit": 3}),
        )
        self.assertEqual(
            strategic_calls[0],
            (
                True,
                "allies",
                {
                    "kind": "air_attack",
                    "group": "theater_assets",
                    "offset": 4,
                    "limit": 5,
                },
            ),
        )

    def test_server_adapter_forwards_situation_bbox(self):
        if str(ROOT) not in sys.path:
            sys.path.insert(0, str(ROOT))
        from uoc2_mcp.server import MCPServer

        server = MCPServer("allies", auto_launch=False, observe=False)
        recorded = []

        def fake_rpc(method, params=None, *, timeout=30.0):
            recorded.append((method, params))
            return {"read_only": True, "seat": "allies", "revision": "2:0:57"}

        server._rpc_game = fake_rpc
        response = server._call_tool_unlogged(
            "uoc2_get_situation", {"bbox": [1, 1, 4, 2]}
        )
        self.assertFalse(response["isError"])
        self.assertTrue(response["structuredContent"]["data"]["read_only"])
        self.assertEqual(recorded, [("get_situation", {"bbox": [1, 1, 4, 2]})])
        response = server._call_tool_unlogged(
            "uoc2_get_situation",
            {"bbox": [1, 1, 4, 2], "overlays": ["movement"]},
        )
        self.assertFalse(response["isError"])
        self.assertEqual(recorded[-1], (
            "get_situation", {"bbox": [1, 1, 4, 2], "overlays": ["movement"]},
        ))


if __name__ == "__main__":
    unittest.main()
