"""Regression tests for full-game usability findings (no game process needed)."""

from __future__ import annotations

import importlib.util
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]


def load_file(module_name: str, path: Path):
    spec = importlib.util.spec_from_file_location(module_name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


D = load_file("_uoc2_mcp_domain_interaction_test", ROOT / "bridge" / "domain.py").__dict__
B = load_file("_uoc2_mcp_bridge_interaction_test", ROOT / "bridge" / "bridge.py")


class EventPaginationTests(unittest.TestCase):
    def setUp(self):
        B._EVENT_LOG = [
            {"event_id": i, "type": "move", "summary": f"event-{i}"}
            for i in range(1, 218)
        ]
        B._EVENT_SEQ = 217

    def tearDown(self):
        B._EVENT_LOG = []
        B._EVENT_SEQ = 0
        B._EVENT_GAME_ID = None

    def test_next_since_event_id_pages_without_skipping_101(self):
        first = B._events_page(0, 100)
        self.assertEqual([event["event_id"] for event in first["events"]], list(range(1, 101)))
        self.assertEqual(first["cursor"], 217)  # global high-water mark, not the page end
        self.assertEqual(first["next_since_event_id"], 100)
        self.assertTrue(first["has_more"])
        second = B._events_page(first["next_since_event_id"], 100)
        self.assertEqual(second["events"][0]["event_id"], 101)
        self.assertEqual(second["events"][-1]["event_id"], 200)
        self.assertEqual(second["next_since_event_id"], 200)
        self.assertTrue(second["has_more"])
        third = B._events_page(second["next_since_event_id"], 100)
        self.assertEqual(third["events"][0]["event_id"], 201)
        self.assertEqual(third["events"][-1]["event_id"], 217)
        self.assertFalse(third["has_more"])
        self.assertEqual(third["next_since_event_id"], 217)
        self.assertEqual(
            [event["event_id"] for page in (first, second, third) for event in page["events"]],
            list(range(1, 218)),
        )

    def test_since_boundary_is_explicitly_exclusive(self):
        # The real observation: first page ended at 100; passing 101 because
        # the caller wanted the next event skipped event 101.
        page = B._events_page(101, 100)
        self.assertEqual(page["events"][0]["event_id"], 102)
        self.assertNotIn(101, [event["event_id"] for event in page["events"]])
        self.assertIn("exclusive", page["since_semantics"])
        self.assertIn(">", page["since_semantics"])
        self.assertIn("next_since_event_id", page["since_semantics"] + page["hint"])
        self.assertEqual(page["newest_available_event_id"], 217)
        self.assertEqual(page["oldest_available_event_id"], 1)


class _FinishedView:
    view_faction = "allies"
    phasing_faction = "axis"
    turn = 11
    phase = 1
    num_turns = 11
    hotseat = True

    def __init__(self, *, finished=True):
        self.finished = finished
        self._game = types.SimpleNamespace(ar_ord=534, ar_list=[])
        self.debrief_calls = 0

    def is_game_finished(self):
        return self.finished

    def is_in_deployment_phase(self):
        return False
    def is_viewer_phasing(self):
        return False

    def debrief_info(self):
        self.debrief_calls += 1
        return types.SimpleNamespace(
            standalone=True,
            campaign_name=None,
            player_faction="allies",
            win=True,
            victory_level="victory",
            scenario_score=87,
            scenario_prestige=12,
            scenario_supply=50,
            enemy_kia=21,
            enemy_prisoners=3,
            milestones=[],
            losses_nationality={"us": 2},
            losses_equipment={"sherman": 1},
        )


def _app_and_view(finished: bool):
    view = _FinishedView(finished=finished)
    ui = types.SimpleNamespace(_game=view._game, turn_seq=("axis", "allies"))
    ctrl = types.SimpleNamespace(state="active.phasing", game_proxy=ui)
    app = types.SimpleNamespace(
        ctrl=types.SimpleNamespace(world_ctrl=ctrl),
        sys=types.SimpleNamespace(),
    )
    D["_VIEW_CACHE"][(id(view._game), "allies")] = view
    return app, view, ctrl


class FinishedGameReadTests(unittest.TestCase):
    def tearDown(self):
        D["_VIEW_CACHE"].clear()

    def test_finished_status_is_not_active_but_debrief_read_succeeds(self):
        app, view, _ctrl = _app_and_view(True)
        status = D["get_status"](app, "allies")
        self.assertEqual(status["phase"], "finished")
        self.assertFalse(status["can_act"])
        self.assertTrue(status["finished"])
        self.assertIn("read-only", status["notice"].lower())
        info = D["get_extra_info"](app, "allies", ["debrief"])
        self.assertTrue(info["read_only"])
        self.assertEqual(info["included"], ["debrief"])
        self.assertNotIn("errors", info)
        debrief = info["debrief"]
        self.assertTrue(debrief["available"])
        self.assertEqual(debrief["win"], True)
        self.assertEqual(debrief["scenario_score"], 87)
        self.assertEqual(debrief["losses_nationality"], {"us": 2})
        self.assertEqual(debrief["source"], "GameProxy.debrief_info()")
        self.assertEqual(view.debrief_calls, 1)

    def test_finished_allows_pure_reads_but_still_blocks_actions(self):
        app, view, ctrl = _app_and_view(True)
        read_ctrl, read_view = D["_require_agent_turn"](app, "allies", allow_finished=True)
        self.assertIs(read_ctrl, ctrl)
        self.assertIs(read_view, view)
        with self.assertRaises(D["DomainError"]) as caught:
            D["_require_agent_turn"](app, "allies")
        self.assertEqual(caught.exception.code, "not_your_turn")
        # No action path was widened: preview/execute still use the default gate.
        with self.assertRaises(D["DomainError"]) as caught2:
            D["preview_action"](app, "allies", {"kind": "undo"})
        self.assertEqual(caught2.exception.code, "not_your_turn")

    def test_human_turn_reads_remain_blocked_after_the_fix(self):
        app, view, _ctrl = _app_and_view(False)
        status = D["get_status"](app, "allies")
        self.assertEqual(status["phase"], "human_turn")
        self.assertFalse(status["finished"])
        with self.assertRaises(D["DomainError"]) as caught:
            D["get_extra_info"](app, "allies", ["history"])
        self.assertEqual(caught.exception.code, "not_your_turn")

    def test_debrief_is_unavailable_while_game_is_in_progress(self):
        app, view, _ctrl = _app_and_view(False)
        result = D["_final_result"](view)
        self.assertFalse(result["available"])
        self.assertIn("still in progress", result["reason"])
        self.assertEqual(view.debrief_calls, 0)


class OptionNarrowingTests(unittest.TestCase):
    def test_public_option_filter_and_page(self):
        options = [
            {"kind": "security_unit", "to": [1, 1]},
            {"kind": "deploy", "unit_id": 7},
            {"kind": "security_unit", "to": [1, 2]},
            {"kind": "security_unit", "to": [1, 3]},
        ]
        page, matching, next_offset = D["_slice_public_options"](
            options, kind="security_unit", offset=1, limit=2
        )
        self.assertEqual([item["to"] for item in page], [[1, 2], [1, 3]])
        self.assertEqual(matching, 3)
        self.assertIsNone(next_offset)
        page0, _matching, next0 = D["_slice_public_options"](
            options, kind="security_unit", offset=0, limit=2
        )
        self.assertEqual(len(page0), 2)
        self.assertEqual(next0, 2)
        with self.assertRaises(D["DomainError"]) as caught:
            D["_slice_public_options"](options, kind="not_a_kind", offset=0, limit=None)
        self.assertEqual(caught.exception.code, "invalid_argument")
        for invalid in ({"offset": -1}, {"limit": 0}, {"limit": 501}):
            with self.assertRaises(D["DomainError"]):
                D["_normalise_option_selection"](invalid.get("kind"), **{
                    key: value for key, value in invalid.items() if key != "kind"
                })

    def test_strategic_options_group_kind_and_page_keep_actions_intact(self):
        internal = [
            {"group": "theater_assets", "public": {"kind": "air_attack", "target_id": 1}},
            {"group": "theater_assets", "public": {"kind": "air_attack", "target_id": 2}},
            {"group": "theater_assets", "public": {"kind": "air_attack", "target_id": 3}},
            {"group": "cards", "public": {"kind": "play_card", "card_position": 4}},
        ]
        context = {
            key: []
            for key in (
                "theater_assets", "cards_in_hand", "card_store", "prepositioned_assets",
                "enroute_hqs", "enroute_units", "enemy_enroute_hqs", "enemy_enroute_units",
                "logistics", "supply_network", "pending_cards", "hq_upgrades",
            )
        }
        ctrl = types.SimpleNamespace(
            game_proxy=types.SimpleNamespace(undo_possible=lambda: False)
        )
        view = types.SimpleNamespace()
        replacements = {
            "_require_agent_turn": lambda app, seat: (ctrl, view),
            "_special_internal_options": lambda app, view: (internal, [], context),
            "_direct_hqs": lambda view: [],
            "_supply_network_snapshot": lambda view: {"available_trucks": 0},
            "_revision": lambda view: "11:1:534",
        }
        with patch.dict(D, replacements):
            result = D["get_strategic_options"](
                None, "allies", group="theater_assets", kind="air_attack", offset=0, limit=2
            )
            self.assertEqual(result["returned_option_count"], 2)
            self.assertEqual(result["matching_option_count"], 3)
            self.assertEqual(result["total_option_count"], 3)
            self.assertEqual(result["next_offset"], 2)
            self.assertTrue(result["has_more"])
            self.assertEqual(list(result["options"]), ["theater_assets"])
            self.assertEqual(
                [item["target_id"] for item in result["options"]["theater_assets"]], [1, 2]
            )
            self.assertEqual(result["returned_option_counts_by_kind"], {"air_attack": 2})
            second = D["get_strategic_options"](
                None, "allies", group="theater_assets", kind="air_attack",
                offset=result["next_offset"], limit=2,
            )
            self.assertEqual(
                [item["target_id"] for item in second["options"]["theater_assets"]], [3]
            )
            self.assertFalse(second["has_more"])
            with self.assertRaises(D["DomainError"]) as caught:
                D["get_strategic_options"](None, "allies", kind="no_such_kind")
            self.assertEqual(caught.exception.code, "invalid_argument")

    def test_hq_options_kind_and_page_report_total_and_resume_offset(self):
        hq = types.SimpleNamespace(id=21, faction="allies", branches={}, branch_levels={})
        view = types.SimpleNamespace(view_faction="allies", get_hq=lambda hid: hq)
        ctrl = types.SimpleNamespace()
        internal = [
            {"public": {"kind": "security_unit", "steps": 1, "to": [1, 1]}},
            {"public": {"kind": "security_unit", "steps": 2, "to": [1, 1]}},
            {"public": {"kind": "security_unit", "steps": 3, "to": [1, 1]}},
            {"public": {"kind": "deploy", "unit_id": 7}},
        ]
        replacements = {
            "_require_agent_turn": lambda app, seat: (ctrl, view),
            "_hq_internal_options": lambda view, hid: (internal, []),
            "_hq_summary": lambda app, view, hq: {"id": 21},
            "_hq_action_variants": lambda hq: [],
            "_revision": lambda view: "4:0:183",
        }
        with patch.dict(D, replacements):
            result = D["get_hq_options"](
                None, "allies", 21, kind="security_unit", offset=1, limit=1
            )
            self.assertEqual(result["total_option_count"], 4)
            self.assertEqual(result["matching_option_count"], 3)
            self.assertEqual(result["option_count"], 1)
            self.assertEqual(result["options"][0]["steps"], 2)
            self.assertTrue(result["has_more"])
            self.assertEqual(result["next_offset"], 2)
            self.assertEqual(result["filters"], {"kind": "security_unit", "offset": 1, "limit": 1})
            self.assertEqual(result["revision"], "4:0:183")


if __name__ == "__main__":
    unittest.main()
