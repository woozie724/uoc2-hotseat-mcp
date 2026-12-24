"""Guard rails for the semantic plan/execute tool.

This module is intentionally pure: it interprets the compact before/after
summary returned by the game bridge and does not implement any game rules.
"""

from __future__ import annotations

from typing import Any


DEFAULT_STOP_ON = [
    "combat",
    "unexpected_position",
    "unexpected_action_points",
    "new_enemy",
    "new_intel_marker",
    "friendly_step_loss",
    "friendly_unit_lost",
    "objective_change",
]
ALLOWED_STOP_ON = set(DEFAULT_STOP_ON) | {"any_hq_change"}
COMBAT_LIKE_ACTION_TYPES = {
    "combat",
    "naval_assault",
    "tactical_naval_assault",
    "tactical_naval_in_fow",
    "pindown",
    "set_piece_attack",
    "suppressive_fire",
    "assault_crossing",
}


def evaluate_stop_conditions(
    result: dict[str, Any], stop_on: list[str] | tuple[str, ...], seat: str
) -> list[str]:
    """Return the semantic stop conditions triggered by one full action result.

    Loss and objective guards need the native ``action_record`` that is only
    present in a full receipt.  Missing it is a guard evaluation error, never
    evidence that those conditions did not occur.  Callers using a default
    summary for display must keep the full receipt for this evaluation.
    """
    enabled = {str(item) for item in stop_on}
    triggered: list[str] = []
    action_type = str(result.get("action_type") or "")
    record_value = result.get("action_record")
    record_available = isinstance(record_value, dict)
    record_required = "objective_change" in enabled or (
        "friendly_step_loss" in enabled and action_type in COMBAT_LIKE_ACTION_TYPES
    )
    if record_required and not record_available:
        raise ValueError(
            "evaluate_stop_conditions needs a full action_record to evaluate "
            "objective_change/friendly_step_loss; the summary receipt is display-only."
        )
    record = record_value if record_available else {}
    if "combat" in enabled and action_type in COMBAT_LIKE_ACTION_TYPES:
        triggered.append("combat")
    move_outcome = result.get("move_outcome")
    if isinstance(move_outcome, dict):
        if (
            "unexpected_position" in enabled
            and move_outcome.get("requested_to") is not None
            and move_outcome.get("reached_requested_destination") is False
        ):
            triggered.append("unexpected_position")
        if "unexpected_action_points" in enabled and (
            move_outcome.get("movement_points_match_plan") is False
            or move_outcome.get("action_points_match_plan") is False
        ):
            triggered.append("unexpected_action_points")

    changed_units = result.get("changed_units") or []
    for unit in changed_units:
        if not isinstance(unit, dict):
            continue
        changes = unit.get("changes") or {}
        if unit.get("removed_from_view_after_action"):
            if "friendly_unit_lost" in enabled and unit.get("faction") == seat:
                triggered.append("friendly_unit_lost")
            continue
        if "new_enemy" in enabled and unit.get("faction") != seat and "now_visible" in changes:
            triggered.append("new_enemy")
    intel_changes = result.get("intel_marker_changes")
    if (
        "new_intel_marker" in enabled
        and isinstance(intel_changes, dict)
        and bool(intel_changes.get("new"))
    ):
        triggered.append("new_intel_marker")
    # "steps" in a unit diff is the active-step count; suppression lowers it
    # temporarily too. A real friendly step loss is the combat record's
    # att_killed value, not the active-step delta.
    if (
        "friendly_step_loss" in enabled
        and action_type in COMBAT_LIKE_ACTION_TYPES
        and int(record.get("att_killed") or 0) > 0
    ):
        triggered.append("friendly_step_loss")

    if "objective_change" in enabled and (
        record.get("captured_objectives") or record.get("freed_objectives")
    ):
        triggered.append("objective_change")
    if "any_hq_change" in enabled and (result.get("changed_headquarters") or []):
        triggered.append("any_hq_change")

    # Keep declaration order stable and remove duplicates.
    unique: list[str] = []
    for name in stop_on:
        if name in triggered and name not in unique:
            unique.append(name)
    return unique


def summarize_plan_step(result: dict[str, Any], seat: str | None = None) -> dict[str, Any]:
    """Public one-step record for the plan tool (smaller than a raw action result)."""
    changed_units = result.get("changed_units") or []
    changed_hqs = result.get("changed_headquarters") or []
    record: dict[str, Any] = {
        "action_type": result.get("action_type"),
        "summary": result.get("summary") or "",
        "revision_after": result.get("state_revision"),
        "changed_units": len(changed_units),
        "changed_headquarters": len(changed_hqs),
        "changed_unit_ids": [
            item.get("id") for item in changed_units if isinstance(item, dict)
        ],
        "changed_hq_ids": [
            item.get("id") for item in changed_hqs if isinstance(item, dict)
        ],
        "visualization": result.get("visualization"),
    }
    new_enemy_ids = [
        item.get("id")
        for item in changed_units
        if isinstance(item, dict)
        and seat is not None
        and item.get("faction") != seat
        and "now_visible" in (item.get("changes") or {})
    ]
    lost_contact_ids = [
        item.get("id")
        for item in changed_units
        if isinstance(item, dict)
        and seat is not None
        and item.get("faction") != seat
        and item.get("removed_from_view_after_action")
    ]
    if new_enemy_ids:
        record["new_enemy_ids"] = new_enemy_ids
    if lost_contact_ids:
        record["lost_contact_enemy_ids"] = lost_contact_ids
    for key in ("combat_losses", "left_hq_range_unit_ids"):
        if key in result:
            record[key] = result[key]
    if isinstance(result.get("move_outcome"), dict):
        record["move_outcome"] = result["move_outcome"]
    if isinstance(result.get("intel_marker_changes"), dict):
        record["intel_marker_changes"] = result["intel_marker_changes"]
    return record
