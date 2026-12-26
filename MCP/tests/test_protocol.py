"""Protocol-level tests that do not require a running game."""

from __future__ import annotations

import io
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from uoc2_mcp.server import (  # noqa: E402
    ACTION_KINDS,
    ACTION_SCHEMA,
    MCPServer,
    _apply_history_query,
    _read_message,
    _write_message,
)
from uoc2_mcp.session import BridgeError, MCPUserError  # noqa: E402


class FakeGame:
    def rpc(self, *args, **kwargs):
        raise MCPUserError("game_not_running", "No game in this unit test.")

    def ensure_connected(self, *, auto_launch=False):
        raise MCPUserError("game_not_running", "No game in this unit test.")


class ProtocolTests(unittest.TestCase):
    def setUp(self):
        self.server = MCPServer("axis", auto_launch=False, observe=False)
        self.server.game = FakeGame()

    def request(self, method, params=None, request_id=1):
        return self.server._handle(
            {"jsonrpc": "2.0", "id": request_id, "method": method, "params": params or {}}
        )

    def test_initialize_negotiates_supported_protocol(self):
        response = self.request(
            "initialize",
            {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "test", "version": "1"}},
        )
        self.assertEqual(response["result"]["protocolVersion"], "2025-06-18")
        self.assertEqual(response["result"]["serverInfo"]["name"], "uoc2-hotseat")
        self.assertIn("tools", response["result"]["capabilities"])

    def test_initialize_falls_back_for_unknown_protocol(self):
        response = self.request("initialize", {"protocolVersion": "1999-01-01"})
        self.assertEqual(response["result"]["protocolVersion"], "2025-06-18")

    def test_launch_binds_spectator_seat_even_before_gameplay(self):
        session = {"pid": 1, "bridge_version": "0.7.0"}
        status = {"phase": "menu", "spectator": {"active": False}}
        with patch.object(self.server.game, "ensure_connected", return_value=session), \
                patch.object(self.server.game, "rpc", return_value=status) as rpc:
            result = self.server.call_tool("uoc2_launch_game", {})
        rpc.assert_called_once_with("status", {"seat": "axis"}, timeout=10, auto_launch=False)
        self.assertEqual(result["structuredContent"]["data"]["spectator"], status["spectator"])

    def test_tools_list_has_unique_names_and_object_schemas(self):
        response = self.request("tools/list")
        tools = response["result"]["tools"]
        names = [tool["name"] for tool in tools]
        self.assertEqual(len(names), len(set(names)))
        self.assertEqual(len(names), 23)
        self.assertIn("uoc2_check_end_turn", names)
        self.assertIn("uoc2_status", names)
        self.assertIn("uoc2_execute_action", names)
        self.assertIn("uoc2_turn_digest", names)
        self.assertIn("uoc2_unit_guidance", names)
        self.assertIn("uoc2_execute_plan", names)
        self.assertIn("uoc2_get_action_detail", names)
        self.assertIn("uoc2_get_events", names)
        self.assertIn("uoc2_get_strategic_options", names)
        self.assertIn("uoc2_get_extra_info", names)
        self.assertIn("uoc2_get_situation", names)
        for tool in tools:
            self.assertEqual(tool["inputSchema"]["type"], "object")
            self.assertTrue(tool["description"])

    def test_end_turn_check_only_reads_and_rechecks_each_time(self):
        check = {"revision": "2:0:71", "read_only": True, "issues": {"deployable_units": [5]}}
        with patch.object(self.server, "_rpc_game", side_effect=[
            {"can_act": True, "end_turn_check": check, "other_data": 1},
            {"can_act": False, "phase": "finished"},
        ]) as rpc:
            result = self.server.call_tool("uoc2_check_end_turn", {})
            self.assertEqual(result["structuredContent"]["data"], check)
            self.assertTrue(self.server.call_tool("uoc2_check_end_turn", {})["isError"])
            self.assertEqual([c.args[0] for c in rpc.call_args_list], ["turn_brief", "turn_brief"])
        instructions = self.request("initialize", {})["result"]["instructions"]
        self.assertIn("uoc2_check_end_turn", instructions)

    def test_parity_followup_actions_and_extra_info_subsets_are_in_schema(self):
        self.assertIn("undo", ACTION_KINDS)
        self.assertIn("set_trucks", ACTION_KINDS)
        self.assertEqual(ACTION_SCHEMA["properties"]["changes"]["type"], "array")
        self.assertIn("changes", ACTION_SCHEMA["description"])
        response = self.request("tools/list")
        extra = next(t for t in response["result"]["tools"] if t["name"] == "uoc2_get_extra_info")
        enum = extra["inputSchema"]["properties"]["include"]["items"]["enum"]
        for name in ("overlays", "topbar", "history"):
            self.assertIn(name, enum)
        self.assertNotIn("unsupported native UI", extra["description"])

    def test_interaction_fixes_expose_paging_filters_and_debrief(self):
        tools = {tool["name"]: tool for tool in self.request("tools/list")["result"]["tools"]}
        extra = tools["uoc2_get_extra_info"]
        self.assertIn("debrief", extra["inputSchema"]["properties"]["include"]["items"]["enum"])
        self.assertIn("after the game finishes", extra["description"])
        self.assertIn("post-game replay", extra["description"])
        history_props = extra["inputSchema"]["properties"]
        self.assertEqual(history_props["history_actor"]["enum"], ["allies", "axis"])
        self.assertEqual(history_props["history_limit"]["maximum"], 200)
        for name in ("history_turn", "history_offset", "history_limit"):
            self.assertIn(name, history_props)
        strategic = tools["uoc2_get_strategic_options"]
        props = strategic["inputSchema"]["properties"]
        for name in ("group", "kind", "offset", "limit"):
            self.assertIn(name, props)
        self.assertIn("cards", props["group"]["enum"])
        self.assertEqual(props["limit"]["maximum"], 500)
        hq = tools["uoc2_get_hq_options"]
        for name in ("kind", "offset", "limit"):
            self.assertIn(name, hq["inputSchema"]["properties"])
        events = tools["uoc2_get_events"]
        self.assertIn("since_event_id", events["description"])
        self.assertIn("EXCLUDED", events["description"])
        self.assertIn("next_since_event_id", events["description"])
        self.assertIn("not the page end", events["description"])
        self.assertIn("not a guaranteed outcome", tools["uoc2_preview_action"]["description"])
        self.assertIn("read-only final digest", tools["uoc2_turn_digest"]["description"])

    def test_turn_awareness_and_situation_schema_are_advertised(self):
        tools = {tool["name"]: tool for tool in self.request("tools/list")["result"]["tools"]}
        situation = tools["uoc2_get_situation"]
        self.assertEqual(situation["inputSchema"]["type"], "object")
        self.assertIn("bbox", situation["inputSchema"]["properties"])
        self.assertEqual(situation["inputSchema"]["properties"]["bbox"]["maxItems"], 4)
        overlays = situation["inputSchema"]["properties"]["overlays"]
        self.assertEqual(overlays["items"]["enum"], ["movement", "supply"])
        self.assertIn("eleven aligned text layers", situation["description"])
        self.assertIn("ui_messages", situation["description"])
        self.assertIn("instead of", situation["description"])
        self.assertIn("fog of war", situation["description"])
        digest = tools["uoc2_turn_digest"]["description"]
        self.assertIn("since_last_turn", digest)
        self.assertIn("snapshot saved at your previous end_turn", digest)
        self.assertIn("hidden routes", digest)
        self.assertIn("uoc2_get_situation", tools["uoc2_status"]["description"])
        initialized = self.request(
            "initialize",
            {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "test", "version": "1"}},
        )
        instructions = initialized["result"]["instructions"]
        self.assertIn("since_last_turn", instructions)
        self.assertIn("uoc2_get_situation", instructions)
        self.assertIn("current native UI messages", instructions)
        self.assertIn("overlays=['movement','supply']", instructions)
        self.assertIn("complete post-game data replay", instructions)
        self.assertIn("history_offset", instructions)

    def test_notifications_get_no_response(self):
        self.assertIsNone(self.request("notifications/initialized"))
        self.assertIsNone(self.request("notifications/cancelled"))

    def test_unknown_method_and_tool_are_json_rpc_errors(self):
        response = self.request("made/up", request_id=9)
        self.assertEqual(response["id"], 9)
        self.assertEqual(response["error"]["code"], -32601)
        response = self.request("tools/call", {"name": "not-a-tool", "arguments": {}}, request_id=10)
        self.assertEqual(response["error"]["code"], -32602)

    def test_ping(self):
        self.assertEqual(self.request("ping", request_id=3), {"jsonrpc": "2.0", "id": 3, "result": {}})

    def test_tool_error_without_game_is_content_error_not_crash(self):
        response = self.request("tools/call", {"name": "uoc2_status", "arguments": {}})
        result = response["result"]
        self.assertTrue(result["isError"])
        payload = json.loads(result["content"][0]["text"])
        self.assertEqual(payload["error"]["code"], "game_not_running")

    def test_missing_required_argument_is_reported_as_tool_error(self):
        response = self.request("tools/call", {"name": "uoc2_get_unit", "arguments": {}})
        self.assertTrue(response["result"]["isError"])
        payload = json.loads(response["result"]["content"][0]["text"])
        self.assertEqual(payload["error"]["code"], "invalid_arguments")

    def test_newline_and_content_length_framing(self):
        newline = io.BytesIO(b'{"jsonrpc":"2.0","id":1,"method":"ping"}\n')
        obj, framing = _read_message(newline)
        self.assertEqual(framing, "newline")
        self.assertEqual(obj["method"], "ping")
        payload = b'{"jsonrpc":"2.0","id":2,"method":"ping"}'
        framed = io.BytesIO(b"Content-Length: " + str(len(payload)).encode() + b"\r\n\r\n" + payload)
        obj, framing = _read_message(framed)
        self.assertEqual(framing, "content-length")
        self.assertEqual(obj["id"], 2)
        out = io.BytesIO()
        _write_message(out, {"jsonrpc": "2.0", "id": 1, "result": {}}, "content-length")
        self.assertTrue(out.getvalue().startswith(b"Content-Length: "))


def _replay_fixture() -> dict:
    rows = [
        (1, 1, 0, "allies", "move"),
        (2, 1, 1, "axis", "move"),
        (3, 1, 1, "axis", "combat"),
        (4, 2, 0, "allies", "air_attack"),
        (5, 2, 1, "axis", "move"),
        (6, 2, 1, "axis", "combat"),
    ]
    records = [
        {
            "ordinal": ordinal,
            "turn": turn,
            "phase": phase,
            "visibility": "postgame_full",
            "actor_faction": actor,
            "record": {"ar_ord": ordinal, "ar_type": action, "unit_id": ordinal},
        }
        for ordinal, turn, phase, actor, action in rows
    ]
    groups = []
    for turn, phase in sorted({(row["turn"], row["phase"]) for row in records}):
        selected = [
            row for row in records if row["turn"] == turn and row["phase"] == phase
        ]
        groups.append(
            {
                "turn": turn,
                "phase": phase,
                "actor_faction": selected[0]["actor_faction"],
                "record_count": len(selected),
                "records": selected,
            }
        )
    return {
        "revision": "2:1:6",
        "included": ["history"],
        "history": {
            "source": "native_history_proxy",
            "records": records,
            "groups": groups,
            "returned": len(records),
            "total_records": len(records),
            "mode": "postgame_full_replay",
            "fog_redacted": False,
            "complete": True,
            "actor_counts": {"allies": 2, "axis": 4},
            "action_type_counts": {"move": 3, "combat": 2, "air_attack": 1},
            "turn_range": {"first": 1, "last": 2},
        },
    }


class HistoryPagingTests(unittest.TestCase):
    def setUp(self):
        self.server = MCPServer("allies", auto_launch=False, observe=False)
        self.calls = []
        self.server._rpc_game = self.fake_rpc

    def fake_rpc(self, method, params=None, *, timeout=30.0):
        self.calls.append((method, params or {}, timeout))
        return _replay_fixture()

    def call(self, arguments):
        response = self.server._call_tool_unlogged("uoc2_get_extra_info", arguments)
        self.assertFalse(response["isError"], response)
        return response["structuredContent"]["data"]["history"]

    def test_actor_filter_pages_cover_every_opponent_record_once(self):
        first = self.call(
            {
                "include": ["history"],
                "history_actor": "axis",
                "history_limit": 2,
            }
        )
        self.assertEqual([row["ordinal"] for row in first["records"]], [2, 3])
        self.assertEqual(first["returned"], 2)
        self.assertEqual(first["total_records"], 4)
        self.assertEqual(first["native_total_records"], 6)
        self.assertFalse(first["complete"])
        self.assertEqual(first["fog_redacted"], False)
        self.assertEqual(first["actor_counts"], {"axis": 4})
        self.assertEqual(first["action_type_counts"], {"move": 2, "combat": 2})
        self.assertEqual(first["turn_range"], {"first": 1, "last": 2})
        self.assertEqual(len(first["groups"]), 1)
        self.assertEqual(first["groups"][0]["record_count"], 2)
        self.assertEqual([r["ordinal"] for r in first["groups"][0]["records"]], [2, 3])
        page = first["pagination"]
        self.assertTrue(page["has_more"])
        self.assertEqual(page["next_offset"], 2)
        self.assertEqual(page["matched_records"], 4)
        self.assertEqual(page["total_records"], 4)
        self.assertEqual(page["native_total_records"], 6)
        self.assertEqual(page["filters"], {"actor": "axis", "turn": None})
        next_call = self.call(
            {
                "include": ["history"],
                "history_actor": "axis",
                "history_limit": 2,
                "history_offset": page["next_offset"],
            }
        )
        self.assertEqual([row["ordinal"] for row in next_call["records"]], [5, 6])
        self.assertEqual(
            [row["ordinal"] for row in first["records"] + next_call["records"]],
            [2, 3, 5, 6],
        )
        self.assertFalse(next_call["pagination"]["has_more"])
        self.assertIsNone(next_call["pagination"]["next_offset"])
        self.assertEqual(next_call["pagination"]["next_call_hint"], "No further matching records.")
        self.assertEqual(next_call["pagination"]["matched_records"], 4)
        self.assertFalse(next_call["complete"])

        # Actor and turn filters combine; aggregates describe the matched rows,
        # while groups describe only the returned page.
        filtered = self.call(
            {
                "include": ["history"],
                "history_turn": 1,
                "history_offset": 1,
                "history_limit": 2,
            }
        )
        self.assertEqual([row["ordinal"] for row in filtered["records"]], [2, 3])
        self.assertEqual(filtered["total_records"], 3)
        self.assertEqual(filtered["native_total_records"], 6)
        self.assertEqual(filtered["actor_counts"], {"allies": 1, "axis": 2})
        self.assertEqual(filtered["action_type_counts"], {"move": 2, "combat": 1})
        self.assertFalse(filtered["pagination"]["has_more"])
        self.assertEqual(filtered["pagination"]["filters"], {"actor": None, "turn": 1})
        self.assertEqual(len(filtered["groups"]), 1)
        self.assertEqual(filtered["groups"][0]["phase"], 1)
        self.assertEqual(filtered["groups"][0]["record_count"], 2)
        self.assertNotIn("redacted", str(filtered["records"]))

        # The bridge still receives the old, unchanged include-only message.
        self.assertEqual(self.calls[-1][0], "get_extra_info")
        self.assertEqual(self.calls[-1][1], {"include": ["history"]})

    def test_no_history_controls_returns_full_postgame_history(self):
        history = self.call({"include": ["history"]})
        self.assertEqual([row["ordinal"] for row in history["records"]], list(range(1, 7)))
        self.assertTrue(history["complete"])
        self.assertNotIn("pagination", history)
        self.assertEqual(len(history["groups"]), 4)

    def test_history_controls_validation_and_include_requirement(self):
        for name, value in (
            ("history_actor", "neutral"),
            ("history_turn", 0),
            ("history_offset", -1),
            ("history_limit", 0),
            ("history_limit", 201),
        ):
            response = self.server._call_tool_unlogged(
                "uoc2_get_extra_info",
                {"include": ["history"], name: value},
            )
            self.assertTrue(response["isError"])
            payload = response["structuredContent"]
            self.assertEqual(payload["error"]["code"], "invalid_arguments")
        response = self.server._call_tool_unlogged(
            "uoc2_get_extra_info",
            {"include": ["history"], "history_limit": 9000},
        )
        self.assertTrue(response["isError"])
        self.assertEqual(
            response["structuredContent"]["error"]["code"], "invalid_arguments"
        )
        response = self.server._call_tool_unlogged(
            "uoc2_get_extra_info",
            {"include": ["topbar"], "history_limit": 2},
        )
        self.assertTrue(response["isError"])
        self.assertIn("require include=['history']", response["structuredContent"]["error"]["message"])

    def test_live_history_is_not_paged_or_unredacted_by_new_controls(self):
        live = {
            "history": {
                "mode": "fog_safe",
                "fog_redacted": True,
                "complete": False,
                "records": [
                    {
                        "ordinal": 1,
                        "visibility": "opponent_redacted",
                        "record": {"ar_ord": 1, "redacted": True},
                    }
                ],
            }
        }
        self.assertIs(_apply_history_query(live, {"history_limit": 1}), live)
        self.assertEqual(live["history"]["mode"], "fog_safe")
        self.assertTrue(live["history"]["fog_redacted"])
        self.assertNotIn("actor_faction", live["history"]["records"][0])


class TransientReadRetryTests(unittest.TestCase):
    class FlakyGame:
        def __init__(self, *, status_phase="agent_turn", failures=1, active_faction="allies"):
            self.status_phase = status_phase
            self.failures = failures
            self.active_faction = active_faction
            self.calls = []

        def rpc(self, method, params=None, *, timeout=30.0, auto_launch=False):
            self.calls.append((method, params or {}))
            if method == "status":
                return {
                    "phase": self.status_phase,
                    "active_faction": self.active_faction,
                }
            if method != "status" and self.failures > 0:
                self.failures -= 1
                raise BridgeError(
                    "not_your_turn",
                    "The native hotseat handoff is on screen.",
                    {
                        "phase": "handoff",
                        "active_faction": self.active_faction,
                        "ui_state": "active.animation_callback",
                    },
                )
            if method == "get_unit":
                return {"unit": {"id": 113}}
            return {"ok": True}

        def ensure_connected(self, *, auto_launch=False):
            raise AssertionError("not used")

    def setUp(self):
        self.server = MCPServer("allies", auto_launch=False, observe=False)

    def test_read_recovers_when_followup_status_proves_it_is_still_our_turn(self):
        flaky = self.FlakyGame(failures=1)
        self.server.game = flaky
        with patch("uoc2_mcp.server.time.sleep", lambda _seconds: None):
            result = self.server._rpc_game("get_unit", {"unit_id": 113})
        self.assertEqual(result, {"unit": {"id": 113}})
        self.assertEqual([name for name, _params in flaky.calls], ["get_unit", "status", "get_unit"])
        self.assertTrue(all(params.get("seat") == "allies" for _name, params in flaky.calls))
        self.assertEqual(flaky.failures, 0)

    def test_real_handoff_is_not_hidden_and_returns_the_original_error(self):
        flaky = self.FlakyGame(status_phase="handoff", failures=99)
        self.server.game = flaky
        with patch("uoc2_mcp.server.time.sleep", lambda _seconds: None):
            with self.assertRaises(BridgeError) as caught:
                self.server._rpc_game("get_unit", {"unit_id": 113})
        self.assertEqual(caught.exception.code, "not_your_turn")
        self.assertEqual(caught.exception.details.get("phase"), "handoff")
        self.assertEqual(flaky.calls[0][0], "get_unit")
        self.assertEqual(sum(1 for name, _params in flaky.calls if name == "status"), 10)
        self.assertEqual(sum(1 for name, _params in flaky.calls if name == "get_unit"), 1)

    def test_other_seat_or_mutating_method_is_never_retried(self):
        other_seat = self.FlakyGame(failures=1, active_faction="axis")
        self.server.game = other_seat
        with patch("uoc2_mcp.server.time.sleep", lambda _seconds: None):
            with self.assertRaises(BridgeError):
                self.server._rpc_game("get_unit", {"unit_id": 113})
        self.assertEqual([name for name, _params in other_seat.calls], ["get_unit"])

        mutating = self.FlakyGame(failures=1)
        self.server.game = mutating
        with patch("uoc2_mcp.server.time.sleep", lambda _seconds: None):
            with self.assertRaises(BridgeError):
                self.server._rpc_game("execute_action", {"action": {"kind": "move"}})
        self.assertEqual([name for name, _params in mutating.calls], ["execute_action"])


if __name__ == "__main__":
    unittest.main()
