"""Tests for structured, privacy-friendly play telemetry."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from uoc2_mcp.telemetry import Telemetry  # noqa: E402


def response(payload: dict) -> dict:
    text = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    return {"content": [{"type": "text", "text": text}], "structuredContent": payload, "isError": not payload.get("ok")}


class TelemetryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.telemetry = Telemetry(self.root, seat="axis", auto_launch=True)

    def tearDown(self):
        self.temp.cleanup()

    def lines(self, name: str) -> list[dict]:
        path = self.telemetry.run_dir / name
        if not path.exists():
            return []
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]

    def call(self, tool, data, *, ok=True, arguments=None):
        payload = {"ok": ok, "data": data} if ok else {"ok": False, "error": data}
        self.telemetry.record_call(tool, arguments or {}, response(payload), duration_ms=12.5)

    def status(self, phase, can_act, turn=1, revision="1:0:1", faction="axis", phase_index=0):
        return {
            "in_game": True,
            "phase": phase,
            "can_act": can_act,
            "turn": turn,
            "phase_index": phase_index,
            "active_faction": faction,
            "revision": revision if can_act else None,
            "event_cursor": 0,
        }

    def test_one_game_turn_is_recorded_with_calls_and_end_event(self):
        self.call("uoc2_status", {"in_game": False, "phase": "menu", "can_act": False}, arguments={})
        self.call("uoc2_turn_digest", self.status("agent_turn", True), arguments={})
        self.call(
            "uoc2_execute_action",
            {
                "result": {
                    "action_type": "move",
                    "summary": "Unit 1 moved.",
                    "state_revision": "1:0:2",
                },
                "status": self.status("agent_turn", True, revision="1:0:2"),
                "revision": "1:0:2",
                "event_cursor": 1,
                "events": [{"event_id": 1, "type": "move", "summary": "Unit 1 moved."}],
            },
            arguments={"action": {"kind": "move", "unit_id": 1, "to": [2, 2]}},
        )
        self.call(
            "uoc2_end_turn",
            {
                "accepted": True,
                "turn": 1,
                "faction_ending": "axis",
                "previous_revision": "1:0:2",
                "handoff_visible": True,
                "event_cursor": 2,
                "status": self.status("handoff", False, revision=None, faction="allies"),
            },
            arguments={"expected_revision": "1:0:2", "idempotency_key": "k"},
        )
        calls = self.lines("calls.jsonl")
        turns = self.lines("turns.jsonl")
        self.assertEqual(len(calls), 4)
        self.assertEqual([event["event"] for event in turns], ["game_turn_start", "game_turn_end"])
        self.assertEqual(turns[1]["reason"], "agent_end_turn")
        self.assertEqual(turns[1]["call_count"], 3)
        counted = calls[1:4]
        self.assertEqual(turns[1]["response_bytes"], sum(call["response_bytes"] for call in counted))
        self.assertEqual(calls[2]["result_summary"]["action_type"], "move")
        self.assertEqual(calls[3]["result_summary"]["previous_revision"], "1:0:2")
        self.assertEqual(calls[2]["observation"]["phase"], "agent_turn")
        self.assertEqual(calls[2]["observation"]["revision"], "1:0:2")
        self.assertEqual(calls[0]["call_id"], 1)
        self.assertTrue(all("arguments" in call for call in calls))
        self.assertTrue(all("tool" in call and "duration_ms" in call for call in calls))

    def test_turn_can_be_inferred_from_digest_then_closed_by_explicit_end(self):
        self.call("uoc2_turn_digest", self.status("agent_turn", True, phase_index=0))
        turns = self.lines("turns.jsonl")
        self.assertEqual(turns[0]["event"], "game_turn_start")
        self.assertEqual(turns[0]["turn"], 1)
        self.call(
            "uoc2_end_turn",
            {
                "accepted": True,
                "previous_revision": "1:0:1",
                "event_cursor": 1,
                "status": self.status("handoff", False, faction="allies"),
            },
        )
        turns = self.lines("turns.jsonl")
        self.assertEqual(turns[-1]["event"], "game_turn_end")
        self.assertEqual(turns[-1]["call_count"], 2)

    def test_out_of_turn_calls_do_not_open_a_fake_turn(self):
        self.call("uoc2_status", self.status("human_turn", False, faction="allies", revision=None))
        self.assertEqual(self.lines("turns.jsonl"), [])
        self.assertEqual(len(self.lines("calls.jsonl")), 1)

    def test_failed_calls_are_recorded_without_breakage(self):
        self.call("uoc2_execute_action", {"code": "illegal_action", "message": "No."}, ok=False, arguments={"action": {"kind": "move"}})
        call = self.lines("calls.jsonl")[0]
        self.assertFalse(call["ok"])
        self.assertEqual(call["error_code"], "illegal_action")
        self.assertEqual(call["result_summary"], {"error_code": "illegal_action"})

    def test_meta_describes_privacy_and_contains_no_token(self):
        meta = json.loads((self.telemetry.run_dir / "meta.json").read_text(encoding="utf-8"))
        self.assertEqual(meta["kind"], "uoc2_mcp_play_telemetry")
        self.assertEqual(meta["seat"], "axis")
        self.assertIn("does not contain prompts", meta["privacy"])
        self.assertNotIn("token", meta)

    def test_paging_and_partial_extra_info_errors_are_observable(self):
        self.call(
            "uoc2_get_events",
            {
                "events": [{"event_id": i} for i in range(102, 107)],
                "cursor": 217,
                "has_more": True,
                "next_since_event_id": 106,
            },
            arguments={"since_event_id": 101, "limit": 5},
        )
        self.call(
            "uoc2_get_extra_info",
            {
                "included": ["topbar", "history"],
                "errors": {"history": "RuntimeError: unavailable"},
                "topbar": {"theatre_supply_percent": 50},
            },
            arguments={"include": ["topbar", "history"]},
        )
        calls = self.lines("calls.jsonl")
        self.assertEqual(calls[0]["result_summary"]["event_ids"], [102, 103, 104, 105, 106])
        self.assertEqual(calls[0]["result_summary"]["next_since_event_id"], 106)
        self.assertTrue(calls[0]["result_summary"]["has_more"])
        self.assertEqual(calls[1]["result_summary"]["included"], ["topbar", "history"])
        self.assertEqual(calls[1]["result_summary"]["error_keys"], ["history"])


if __name__ == "__main__":
    unittest.main()
