"""Structured, privacy-friendly play telemetry local to the MCP folder.

One MCP server process owns one run directory under observations/. Each tool
call is appended as JSONL together with timing and response size. Game-turn
boundaries are inferred from observed phase/revision fields and from explicit
uoc2_end_turn results. No model prompt, hidden model reasoning, bridge auth
token, or full tool-result body is written here.
"""

from __future__ import annotations

import json
import os
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


SCHEMA_VERSION = 1


def _utc_now() -> tuple[str, int]:
    now = datetime.now(timezone.utc)
    return now.isoformat(), int(now.timestamp() * 1000)


class Telemetry:
    def __init__(self, root: Path, *, seat: str, auto_launch: bool) -> None:
        self.root = root
        self.lock = threading.RLock()
        stamp = time.strftime("%Y%m%d-%H%M%S")
        self.run_id = f"{stamp}-{os.getpid()}-{uuid.uuid4().hex[:6]}"
        self.run_dir = root / self.run_id
        self.run_dir.mkdir(parents=True, exist_ok=True)
        self.calls_path = self.run_dir / "calls.jsonl"
        self.turns_path = self.run_dir / "turns.jsonl"
        self.meta_path = self.run_dir / "meta.json"
        self._call_seq = 0
        self._turn_open = False
        self._turn_key: tuple[Any, ...] | None = None
        self._turn_revision: str | None = None
        self._turn_event_cursor: int | None = None
        self._turn_calls = 0
        self._turn_bytes = 0
        self._last_observation: dict[str, Any] = {}
        self._meta = {
            "schema": SCHEMA_VERSION,
            "kind": "uoc2_mcp_play_telemetry",
            "run_id": self.run_id,
            "server_pid": os.getpid(),
            "started_at_utc": _utc_now()[0],
            "mcp_version": self._version(),
            "seat": seat,
            "auto_launch": bool(auto_launch),
            "privacy": (
                "Contains MCP tool names, their game arguments, sizes, timings and "
                "compact result summaries. It does not contain prompts, model "
                "reasoning, bridge auth tokens, or raw full MCP response bodies."
            ),
        }
        self._write_meta()

    @staticmethod
    def _version() -> str:
        try:
            from . import __version__

            return str(__version__)
        except Exception:
            return "unknown"

    def _write_meta(self) -> None:
        temporary = self.meta_path.with_suffix(".json.tmp")
        temporary.write_text(json.dumps(self._meta, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(temporary, self.meta_path)

    def _append_jsonl(self, path: Path, record: dict[str, Any]) -> None:
        with path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n")
            stream.flush()

    @staticmethod
    def _status_source(data: Any) -> dict[str, Any]:
        if not isinstance(data, dict):
            return {}
        status = data.get("status")
        return status if isinstance(status, dict) else data

    def _observation(self, payload: dict[str, Any], tool: str) -> dict[str, Any]:
        if not payload.get("ok"):
            return {}
        data = payload.get("data")
        if not isinstance(data, dict):
            return {}
        source = self._status_source(data)
        observation: dict[str, Any] = {}
        candidates = {
            "phase": (source, "phase"),
            "active_faction": (source, "active_faction"),
            "turn": (source, "turn"),
            "phase_index": (source, "phase_index"),
            "can_act": (source, "can_act"),
            "finished": (source, "finished"),
            "revision": (source, "revision"),
            "event_cursor": (data, "event_cursor"),
        }
        for output_key, (container, key) in candidates.items():
            if key in container and container[key] is not None:
                observation[output_key] = container[key]
        # A few result-specific observations used by the turn ledger.
        if tool == "uoc2_execute_action" and isinstance(data.get("result"), dict):
            result = data["result"]
            observation["action_type"] = result.get("action_type")
            observation["summary"] = result.get("summary")
            observation["state_revision"] = result.get("state_revision")
            if data.get("status"):
                observation["turn_ended"] = not bool(data["status"].get("can_act"))
        elif tool == "uoc2_execute_plan":
            observation.update(
                {
                    "completed": data.get("completed"),
                    "executed_count": data.get("executed_count"),
                    "next_step_index": data.get("next_step_index"),
                    "stopped_reason": data.get("stopped_reason"),
                    "stopped_detail": data.get("stopped_detail"),
                    "revision": data.get("revision"),
                }
            )
        elif tool == "uoc2_end_turn":
            observation["accepted"] = data.get("accepted")
            observation["handoff_visible"] = data.get("handoff_visible")
        return observation

    @staticmethod
    def _result_summary(tool: str, payload: dict[str, Any]) -> dict[str, Any] | None:
        if not payload.get("ok"):
            error = payload.get("error") or {}
            return {"error_code": error.get("code") or error.get("type") or "unknown"}
        data = payload.get("data")
        if not isinstance(data, dict):
            return None
        if tool == "uoc2_execute_action":
            result = data.get("result") or {}
            return {
                "action_type": result.get("action_type"),
                "summary": result.get("summary"),
                "state_revision": result.get("state_revision"),
                "events": [
                    {
                        "event_id": event.get("event_id"),
                        "type": event.get("type"),
                        "summary": event.get("summary"),
                    }
                    for event in (data.get("events") or [])
                ],
                "event_cursor": data.get("event_cursor"),
                "visualization": result.get("visualization"),
            }
        if tool == "uoc2_execute_plan":
            return {
                "plan_key": data.get("plan_key"),
                "completed": data.get("completed"),
                "executed_count": data.get("executed_count"),
                "next_step_index": data.get("next_step_index"),
                "stopped_reason": data.get("stopped_reason"),
                "stopped_detail": data.get("stopped_detail"),
                "replayed_steps": data.get("replayed_steps"),
                "steps": [
                    {
                        "index": step.get("index"),
                        "action_type": step.get("action_type"),
                        "summary": step.get("summary"),
                        "replayed": step.get("replayed"),
                        "stop_conditions_triggered": step.get("stop_conditions_triggered"),
                        "visualization": step.get("visualization"),
                    }
                    for step in (data.get("steps") or [])
                ],
                "event_cursor": data.get("event_cursor"),
                "revision": data.get("revision"),
            }
        if tool == "uoc2_end_turn":
            return {
                "accepted": data.get("accepted"),
                "turn": data.get("turn"),
                "faction_ending": data.get("faction_ending"),
                "previous_revision": data.get("previous_revision"),
                "handoff_visible": data.get("handoff_visible"),
                "event_cursor": data.get("event_cursor"),
            }
        if tool == "uoc2_get_events":
            return {
                "cursor": data.get("cursor"),
                "event_ids": [event.get("event_id") for event in (data.get("events") or [])],
                "has_more": data.get("has_more"),
                "next_since_event_id": data.get("next_since_event_id"),
            }
        if tool == "uoc2_get_extra_info":
            return {
                "included": data.get("included"),
                "error_keys": sorted((data.get("errors") or {}).keys()),
            }
        return None

    def _write_turn_event(self, event: str, *, reason: str | None = None) -> None:
        if self._turn_key is None:
            return
        turn, phase_index, faction = self._turn_key
        utc, epoch_ms = _utc_now()
        record: dict[str, Any] = {
            "schema": SCHEMA_VERSION,
            "run_id": self.run_id,
            "event": event,
            "time_utc": utc,
            "epoch_ms": epoch_ms,
            "turn": turn,
            "phase_index": phase_index,
            "faction": faction,
            "revision": self._turn_revision,
            "event_cursor": self._turn_event_cursor,
        }
        if reason:
            record["reason"] = reason
        if event == "game_turn_end":
            record["call_count"] = self._turn_calls
            record["response_bytes"] = self._turn_bytes
        self._append_jsonl(self.turns_path, record)

    def _close_turn(self, reason: str) -> None:
        if not self._turn_open:
            return
        self._write_turn_event("game_turn_end", reason=reason)
        self._turn_open = False
        self._turn_key = None
        self._turn_calls = 0
        self._turn_bytes = 0

    def _update_turn_ledger(self, tool: str, payload: dict[str, Any], observation: dict[str, Any], byte_count: int) -> None:
        data = payload.get("data") if payload.get("ok") else None
        data = data if isinstance(data, dict) else {}

        # Explicit turn ending is the clearest boundary.
        if tool == "uoc2_end_turn" and payload.get("ok") and data.get("accepted"):
            if self._turn_open:
                # Count this end_turn call before closing its ledger entry.
                self._turn_calls += 1
                self._turn_bytes += byte_count
                self._close_turn("agent_end_turn")
            return

        phase = observation.get("phase")
        turn = observation.get("turn")
        can_act = observation.get("can_act")
        if phase == "agent_turn" and can_act is True and turn is not None:
            key = (
                int(turn),
                int(observation.get("phase_index") or 0),
                str(observation.get("active_faction") or ""),
            )
            if self._turn_open and key != self._turn_key:
                self._close_turn("new_turn_detected")
            if not self._turn_open:
                self._turn_open = True
                self._turn_key = key
                self._turn_revision = observation.get("revision")
                self._turn_event_cursor = observation.get("event_cursor")
                self._turn_calls = 0
                self._turn_bytes = 0
                self._write_turn_event("game_turn_start")
            if observation.get("revision") is not None:
                self._turn_revision = str(observation["revision"])
            if observation.get("event_cursor") is not None:
                self._turn_event_cursor = observation["event_cursor"]
            self._turn_calls += 1
            self._turn_bytes += byte_count
            return

        # Any successful observation that explicitly leaves the agent's active
        # turn closes an unfinished ledger entry. Human handoffs normally
        # already closed it via uoc2_end_turn.
        if self._turn_open and phase in {"handoff", "human_turn", "finished"}:
            self._close_turn("left_agent_turn")
            return
        if self._turn_open:
            self._turn_calls += 1
            self._turn_bytes += byte_count

    def record_call(
        self,
        tool: str,
        arguments: dict[str, Any],
        response: dict[str, Any],
        *,
        duration_ms: float,
    ) -> None:
        """Append one tool-call record and maintain the game-turn ledger."""
        try:
            text = response["content"][0]["text"]
            byte_count = len(text.encode("utf-8"))
            payload = response.get("structuredContent") or {}
            with self.lock:
                self._call_seq += 1
                observation = self._observation(payload, tool)
                utc, epoch_ms = _utc_now()
                record: dict[str, Any] = {
                    "schema": SCHEMA_VERSION,
                    "run_id": self.run_id,
                    "call_id": self._call_seq,
                    "time_utc": utc,
                    "epoch_ms": epoch_ms,
                    "tool": tool,
                    "arguments": arguments,
                    "ok": bool(payload.get("ok")),
                    "error_code": (payload.get("error") or {}).get("code") if not payload.get("ok") else None,
                    "duration_ms": round(float(duration_ms), 3),
                    "response_bytes": byte_count,
                    "observation": observation,
                    "result_summary": self._result_summary(tool, payload),
                }
                self._append_jsonl(self.calls_path, record)
                if observation:
                    self._last_observation.update(
                        {key: value for key, value in observation.items() if value is not None}
                    )
                self._update_turn_ledger(tool, payload, observation, byte_count)
        except Exception:
            # Telemetry must never break gameplay. The caller logs failures to
            # its own mcp.log if needed.
            raise
