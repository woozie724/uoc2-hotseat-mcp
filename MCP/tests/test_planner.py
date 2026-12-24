"""Tests for plan guards and the guarded plan executor (no game needed)."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from uoc2_mcp.planner import evaluate_stop_conditions, summarize_plan_step  # noqa: E402
from uoc2_mcp.server import MCPServer  # noqa: E402
from uoc2_mcp.session import BridgeError  # noqa: E402


def change_result(
    *,
    action_type="move",
    record=None,
    changed_units=None,
    changed_hqs=None,
    revision="1:0:2",
    summary="did something.",
):
    return {
        "action_type": action_type,
        "action_record": record or {},
        "changed_units": changed_units or [],
        "changed_headquarters": changed_hqs or [],
        "summary": summary,
        "state_revision": revision,
    }


def payload(result, *, revision="1:0:2", can_act=True, replayed=False, event_cursor=3):
    answer = {
        "result": result,
        "status": {"can_act": can_act, "phase": "agent_turn", "finished": False},
        "revision": revision,
        "event_cursor": event_cursor,
    }
    if replayed:
        answer["replayed"] = True
    return answer


class ScriptedGame:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def rpc(self, method, params=None, *, timeout=30, auto_launch=False):
        self.calls.append((method, dict(params or {})))
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response


class PlannerTests(unittest.TestCase):
    def test_stop_conditions(self):
        result = change_result(
            action_type="combat",
            record={"att_killed": 1, "captured_objectives": [4], "freed_objectives": []},
            changed_units=[
                {"id": 1, "faction": "axis", "changes": {"steps": {"from": 4, "to": 2}}},
                {"id": 2, "faction": "allies", "changes": {"now_visible": {"uv": [3, 4]}}},
                {"id": 3, "faction": "axis", "removed_from_view_after_action": True},
            ],
            changed_hqs=[{"id": 1, "changes": {"command_points": {"from": 6, "to": 4}}}],
        )
        conditions = evaluate_stop_conditions(
            result,
            [
                "combat",
                "new_enemy",
                "friendly_step_loss",
                "friendly_unit_lost",
                "objective_change",
                "any_hq_change",
            ],
            "axis",
        )
        self.assertEqual(
            conditions,
            [
                "combat",
                "new_enemy",
                "friendly_step_loss",
                "friendly_unit_lost",
                "objective_change",
                "any_hq_change",
            ],
        )
        self.assertEqual(evaluate_stop_conditions(result, [], "axis"), [])
        # An enemy step loss is not a friendly step loss.
        enemy_loss = change_result(
            changed_units=[
                {"id": 9, "faction": "allies", "changes": {"steps": {"from": 4, "to": 2}}}
            ]
        )
        self.assertNotIn(
            "friendly_step_loss", evaluate_stop_conditions(enemy_loss, ["friendly_step_loss"], "axis")
        )
        suppression_only = change_result(
            action_type="combat",
            record={"att_killed": 0, "att_suppressed": 1},
            changed_units=[
                {"id": 1, "faction": "axis", "changes": {"steps": {"from": 3, "to": 2}}}
            ],
        )
        self.assertNotIn(
            "friendly_step_loss",
            evaluate_stop_conditions(suppression_only, ["friendly_step_loss"], "axis"),
        )
        tactical = change_result(
            action_type="tactical_naval_assault",
            record={"att_killed": 1, "att_suppressed": 0},
            changed_units=[
                {"id": 1, "faction": "axis", "changes": {"steps": {"from": 3, "to": 2}}}
            ],
        )
        self.assertEqual(
            evaluate_stop_conditions(tactical, ["combat", "friendly_step_loss"], "axis"),
            ["combat", "friendly_step_loss"],
        )

    def test_step_summary_is_compact(self):
        result = change_result(revision="1:0:4", summary="Unit 7 moved.")
        result["changed_units"] = [1, 2]
        record = summarize_plan_step(result)
        self.assertEqual(record["action_type"], "move")
        self.assertEqual(record["summary"], "Unit 7 moved.")
        self.assertEqual(record["changed_units"], 2)
        self.assertEqual(record["revision_after"], "1:0:4")
        self.assertNotIn("action_record", record)

    def test_plan_stops_after_combat_and_does_not_submit_remainder(self):
        server = MCPServer("axis", auto_launch=False, observe=False)
        fake = ScriptedGame(
            [
                payload(change_result(revision="1:0:2"), revision="1:0:2"),
                payload(
                    change_result(action_type="combat", revision="1:0:3", summary="Combat done."),
                    revision="1:0:3",
                ),
                payload(change_result(revision="1:0:4"), revision="1:0:4"),
            ]
        )
        server.game = fake
        result = server.call_tool(
            "uoc2_execute_plan",
            {
                "steps": [{"kind": "move"}, {"kind": "combat"}, {"kind": "move"}],
                "expected_revision": "1:0:1",
                "plan_key": "plan-a",
            },
        )["structuredContent"]["data"]
        self.assertTrue(result["completed"] is False)
        self.assertEqual(result["executed_count"], 2)
        self.assertEqual(result["next_step_index"], 2)
        self.assertEqual(result["stopped_reason"], "stop_condition")
        self.assertEqual(result["stopped_detail"]["conditions"], ["combat"])
        self.assertEqual(len(fake.calls), 2)
        self.assertEqual(fake.calls[0][1]["idempotency_key"], "plan-a:0")
        self.assertEqual(fake.calls[0][1]["expected_revision"], "1:0:1")
        self.assertEqual(fake.calls[1][1]["idempotency_key"], "plan-a:1")
        self.assertEqual(fake.calls[1][1]["expected_revision"], "1:0:2")

    def test_plan_stops_on_action_error_with_completed_prefix(self):
        server = MCPServer("axis", auto_launch=False, observe=False)
        fake = ScriptedGame(
            [
                payload(change_result(revision="1:0:2"), revision="1:0:2"),
                BridgeError("illegal_action", "not legal any more", {"action": {}}),
                payload(change_result(revision="1:0:4"), revision="1:0:4"),
            ]
        )
        server.game = fake
        result = server.call_tool(
            "uoc2_execute_plan",
            {"steps": [{"kind": "move"}, {"kind": "move"}, {"kind": "move"}], "plan_key": "plan-b"},
        )["structuredContent"]["data"]
        self.assertFalse(result["completed"])
        self.assertEqual(result["executed_count"], 1)
        self.assertEqual(result["next_step_index"], 1)
        self.assertEqual(result["stopped_reason"], "action_error")
        self.assertEqual(result["stopped_detail"]["code"], "illegal_action")
        self.assertEqual(len(fake.calls), 2)

    def test_plan_replay_uses_cached_results_without_duplicate_key(self):
        first_payload = payload(
            change_result(revision="1:0:2", summary="cached."), revision="1:0:2", replayed=True
        )
        server = MCPServer("axis", auto_launch=False, observe=False)
        fake = ScriptedGame([first_payload])
        server.game = fake
        result = server.call_tool(
            "uoc2_execute_plan",
            {"steps": [{"kind": "move"}], "plan_key": "retry-key"},
        )["structuredContent"]["data"]
        self.assertTrue(result["completed"])
        self.assertEqual(result["executed_count"], 1)
        self.assertEqual(result["replayed_steps"], 1)
        self.assertEqual(fake.calls[0][1]["idempotency_key"], "retry-key:0")

    def test_plan_rejects_empty_and_unknown_guards(self):
        server = MCPServer("axis", auto_launch=False, observe=False)
        server.game = ScriptedGame([])
        empty = server.call_tool("uoc2_execute_plan", {"steps": []})
        self.assertTrue(empty["isError"])
        unknown = server.call_tool(
            "uoc2_execute_plan", {"steps": [{"kind": "move"}], "stop_on": ["teleport"]}
        )
        self.assertTrue(unknown["isError"])

    def test_execute_action_waits_for_native_animation_before_returning(self):
        from unittest.mock import patch

        server = MCPServer("axis", auto_launch=False, observe=False)
        animating_status = {
            "can_act": False,
            "phase": "agent_animating",
            "animating": True,
            "finished": False,
        }
        final_status = {
            "can_act": True,
            "phase": "agent_turn",
            "animating": False,
            "finished": False,
            "revision": "1:0:2",
        }
        fake = ScriptedGame(
            [
                {
                    "result": change_result(revision="1:0:2", summary="Unit 7 moved."),
                    "status": animating_status,
                    "revision": "1:0:2",
                    "event_cursor": 5,
                },
                final_status,
            ]
        )
        server.game = fake
        with patch("uoc2_mcp.server.time.sleep", return_value=None):
            answer = server.call_tool(
                "uoc2_execute_action",
                {"action": {"kind": "move"}, "expected_revision": "1:0:1"},
            )["structuredContent"]
        self.assertTrue(answer["ok"])
        data = answer["data"]
        self.assertTrue(data["animation_completed"])
        self.assertFalse(data["status"]["animating"])
        self.assertEqual(data["status"]["phase"], "agent_turn")
        self.assertEqual([method for method, _ in fake.calls], ["execute_action", "status"])


if __name__ == "__main__":
    unittest.main()
