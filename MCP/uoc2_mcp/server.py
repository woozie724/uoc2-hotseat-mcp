"""MCP stdio server for playing Unity of Command 2 hotseat as one seat."""

from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import time
import traceback
import uuid
from pathlib import Path
from typing import Any

from . import __version__
from .compact import COMPACT_NOTE, compact_data
from .planner import (
    ALLOWED_STOP_ON,
    DEFAULT_STOP_ON,
    evaluate_stop_conditions,
    summarize_plan_step,
)
from .session import BridgeError, GameClient, LOG_DIR, MCPUserError, ROOT
from .telemetry import Telemetry


SUPPORTED_PROTOCOL_VERSIONS = ("2025-06-18", "2025-03-26", "2024-11-05")
DEFAULT_PROTOCOL_VERSION = "2025-06-18"
# A read arriving between a just-finished native animation and the controller's
# restored active.phasing state can briefly look like a handoff. These methods
# are side-effect free; on that specific transient signal, re-read status and
# retry the read. Real handoffs never satisfy the ready-status condition.
NON_RETRYABLE_RPC_METHODS = frozenset({"execute_action", "end_turn", "status", "close_game_tips"})
TRANSIENT_SELF_TURN_RETRY_ATTEMPTS = 10
TRANSIENT_SELF_TURN_RETRY_DELAY_SECONDS = 0.15
COMPACT_TOOL_NAMES = frozenset(
    {
        "uoc2_list_units",
        "uoc2_unit_guidance",
        "uoc2_get_unit_options",
        "uoc2_get_hq_options",
        "uoc2_get_strategic_options",
    }
)
COMPACT_SCHEMA_PROPERTY = {
    "type": "boolean",
    "default": False,
    "description": (
        "Return optional lossless columnar tables for list fields. "
        + COMPACT_NOTE
    ),
}
OPTION_IDS_SCHEMA_PROPERTY = {
    "type": "boolean",
    "default": True,
    "description": (
        "Attach opaque snapshot-bound option_id handles to returned actions (default true). "
        "In uoc2_execute_plan all step handles are resolved once against the plan's starting revision. "
        "Set false when you will submit full direct action objects and want to omit handle overhead."
    ),
}


def _strip_option_ids(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            key: _strip_option_ids(item)
            for key, item in value.items()
            if key != "option_id"
        }
    if isinstance(value, list):
        return [_strip_option_ids(item) for item in value]
    return value

ACTION_KINDS = [
    "move",
    "combat",
    "no_retreat",
    "entrenchment",
    "rearguard",
    "elastic_defense",
    "supply_emergency",
    "supply_dump",
    "motor_pool",
    "pindown",
    "set_piece_attack",
    "suppressive_fire",
    "assault_crossing",
    "recon_in_force",
    "river_crossing",
    "bridge_repair",
    "bridge_destroy",
    "bridge_create",
    "hq_move",
    "reorg",
    "deploy",
    "transfer",
    "security_unit",
    "air_attack",
    "saturation_strike",
    "flying_artillery",
    "naval_bombardment",
    "air_supply",
    "long_range_recon",
    "precision_bombing",
    "naval_landing",
    "para_drop",
    "naval_assault",
    "tactical_para_drop",
    "tactical_naval_landing",
    "tactical_naval_in_fow",
    "tactical_naval_assault",
    "play_card",
    "recoup_card",
    "change_card_position",
    "card_truck",
    "power_hq",
    "card_elite_store",
    "card_espionage",
    "card_arty_prep",
    "card_sabotage",
    "enroute_hq",
    "enroute_unit",
    "deploy_truck",
    "reorg_truck",
    "elite_store_deploy_to_unit",
    "hq_upgrade",
    "add_pending_card",
    "set_trucks",
    "undo",
]

ACTION_SCHEMA = {
    "type": "object",
    "description": (
        "One action object. Best practice: pass an option returned by uoc2_get_unit_options, "
        "uoc2_get_hq_options or uoc2_get_strategic_options unchanged, including its opaque option_id. "
        "You may instead submit only {option_id} or {option_id,expected_revision is a tool argument}. "
        "option_id is bound to this game instance, fixed seat and revision; it stays stable within that snapshot across paging/filtering/compact tables, and expires on state change, undo, reload or new game. "
        "In uoc2_execute_plan all step option_ids are resolved together against the plan's starting revision before step 1; the resolved canonical actions are then natively revalidated one by one against the changing board. "
        "You may submit only the action object {option_id}; put expected_revision/idempotency_key/detail at the tool-argument level. "
        "If no option_id is supplied, kind plus the fields listed below are required. "
        "kind=move: unit_id,to[2],optional ext (true=extended native route mode, default; false=normal). "
        "kind=combat: unit_id,target_id. "
        "unit/HQ actions no_retreat,entrenchment,rearguard,elastic_defense,supply_emergency,"
        "supply_dump,motor_pool: hq_id,unit_id. "
        "pindown,set_piece_attack,suppressive_fire,assault_crossing: hq_id,unit_id,target_id. "
        "recon_in_force,river_crossing,hq_move: hq_id and to[2], plus unit_id for the first two. "
        "bridge_repair,bridge_destroy,bridge_create: hq_id and uvt=[u,v,direction] as three nonnegative integers with direction 0, 1, or 2. get_hq_options already returns this native coordinate triple for bridge options; do not substitute a raw bridge position or a coordinate/river-type pair. "
        "reorg,deploy: hq_id,unit_id,fp_identifier. transfer: hq_id,unit_id,to_unit_id,fp_identifier. "
        "security_unit: hq_id,nationality,to,steps. "
        "air_attack/saturation_strike/flying_artillery/naval_bombardment: target_id. "
        "air_supply: unit_id. long_range_recon: to. precision_bombing: uv or uvt. "
        "naval_landing/para_drop: unit_id,to. naval_assault: unit_id,target_id. "
        "tactical_para_drop/tactical_naval_landing/tactical_naval_in_fow: card_position,to. tactical_naval_assault: card_position,target_id. "
        "play_card/recoup_card/card_elite_store/card_espionage/card_arty_prep: card_position. "
        "card_truck/power_hq: card_position,hq_id. card_sabotage: card_position plus uv or uvt. "
        "change_card_position: from_position,to_position. "
        "enroute_hq: hq_id,to. enroute_unit: unit_id,to. "
        "deploy_truck/reorg_truck: to. elite_store_deploy_to_unit: unit_id,fp_identifier. "
        "hq_upgrade: hq_id,upgrade. add_pending_card: position,card_type,unit_id. "
        "set_trucks: changes=[{uv:[u,v],delta:int}, ...] (native atomic supply-network edit; delta is a truck change, not a final count). "
        "undo: no arguments; available only when the native undo stack is non-empty. "
        "Extra descriptive keys from an option (cp_cost, odds, names, etc.) are ignored when acting directly. If option_id is present, fields you also supply must agree with its bound canonical action; only option_id is needed."
    ),
    "properties": {
        "option_id": {
            "type": "string",
            "description": "Opaque handle issued by an options/list tool for this game, seat and revision. Copy it unchanged; no hidden information is encoded visibly.",
        },
        "kind": {"type": "string", "enum": ACTION_KINDS},
        "unit_id": {"type": ["integer", "null"]},
        "target_id": {"type": "integer"},
        "to_unit_id": {"type": "integer"},
        "hq_id": {"type": "integer"},
        "to": {"type": "array", "items": {"type": "integer"}, "minItems": 2, "maxItems": 2},
        "ext": {
            "type": "boolean",
            "default": True,
            "description": "Move only: true uses the native extended route mode, false uses normal movement. Copy ext from the option; the same endpoint can have different routes/AP in each mode.",
        },
        "uvt": {"type": "array", "items": {"type": "integer"}},
        "uv": {"type": "array", "items": {"type": "integer"}, "minItems": 2, "maxItems": 2},
        "card_position": {"type": "integer"},
        "from_position": {"type": "integer"},
        "to_position": {"type": "integer"},
        "nationality": {"type": "string"},
        "steps": {"type": "integer", "minimum": 1},
        "fp_identifier": {"type": "string"},
        "position": {"type": "integer"},
        "card_type": {"type": "string"},
        "upgrade": {"type": "string"},
        "changes": {
            "type": "array",
            "minItems": 1,
            "items": {
                "type": "object",
                "properties": {
                    "uv": {"type": "array", "items": {"type": "integer"}, "minItems": 2, "maxItems": 2},
                    "delta": {"type": "integer"},
                },
                "required": ["uv", "delta"],
            },
        },
    },
    "anyOf": [{"required": ["option_id"]}, {"required": ["kind"]}],
    "additionalProperties": True,
}


def _tool(name: str, description: str, input_schema: dict[str, Any] | None = None) -> dict[str, Any]:
    return {
        "name": name,
        "description": description,
        "inputSchema": input_schema or {"type": "object", "properties": {}, "additionalProperties": False},
    }


TOOLS = [
    _tool(
        "uoc2_turn_digest",
        "Review logistics_alerts for disconnected hubs, reserves consumed and failed supply checks. "
        "command_alerts lists units outside HQ range and impaired HQs. strength separates suppression and understrength. "
        "PREFERRED starting point on your turn. Read supply_alerts first for friendly supply failures, newly suppressed steps (including specialists), attrition risk and confirmed or possible removals. Compact player-level digest of the whole turn: headline, since_last_turn seat-visible change report against the snapshot saved at your previous end_turn (visible enemy moves/state changes/newly spotted/lost contact, friendly changes, objectives), pending objectives, low-strength warnings, HQ command points, enroute schedules, top-bar supply/trucks, attack opportunities with projected (not guaranteed) forecasts, and recent semantic events. The change report is observational, never reveals hidden routes and cannot be built after a game/bridge restart. Optional since_event_id returns newer agent-action events plus paging metadata. After the game finishes this returns a read-only final digest. Follow with uoc2_get_situation for an integrated spatial view instead of taking desktop screenshots.",
        {
            "type": "object",
            "properties": {"since_event_id": {"type": "integer", "minimum": 0}},
            "additionalProperties": False,
        },
    ),
    _tool(
        "uoc2_close_game_tips",
        "Dismiss only the non-modal startup guide (game_tips) during your idle hotseat turn. "
        "Leaves preferences, other dialogs and game state unchanged. See uoc2_status spectator.game_tips_open.",
    ),
    _tool(
        "uoc2_status",
        "Check hotseat state before doing anything when you are unsure whose turn it is: can_act, can_read, phase, capabilities, active faction, revision. During the human's turn both are false and board reads remain intentionally blocked. phase='finished' and your own phase='agent_deployment' have can_act=false but can_read=true. Deployment/preparation actions and ending deployment are NOT implemented (capabilities report this explicitly); only read-only board inspection is allowed there. Use uoc2_get_situation for the seat-visible integrated view when readable.",
    ),
    _tool(
        "uoc2_launch_game",
        "Launch Unity of Command 2 in a new detached window and load the in-process MCP bridge. If a game is already running it is attached instead. After launch, operate the native game UI to start/load a hotseat game and choose the agent's seat in server args (--seat).",
    ),
    _tool(
        "uoc2_turn_brief",
        "On the agent's turn, get a compact briefing: date, scenario, prestige, scores/total_score, objectives, actionable unit IDs, supply_alerts (suppression and attrition including missing units), and HQ command points. After phase='finished' this remains available read-only and adds the native final_result debrief (win, victory level, final score, losses, milestones).",
    ),
    _tool(
        "uoc2_get_situation",
        "PREFERRED integrated battlefield overview for spatial reasoning. Use this instead of computer-control screenshots while playing. Combines seat-visible terrain, political control, visibly spotted forces, viewer fog, public stragglers and native route/fort/weather/facility layers into eleven aligned text layers (terrain/control/forces/visibility/roads/rail/rivers/bridges/forts/weather/facilities) plus transport edges. visibility uses V=currently visible, ?=obscured, K=native Movement View known-empty, I=public intel marker; terrain covers every allocated tile, including native CLR clear land and SEA/COAST water, as well as CTY city, CDES ruins, SWP/FSWP swamp, etc.; intact/destroyed forts have F/x. A unit or objective on a clear tile is always drawn on that tile (never a blank 'no map tile'). forces E means currently spotted, not proof an obscured hex is empty. notable_hexes carries full unit details (including seat-visible hq_defense and AP state: raw action_points is a native enum code, not a count; read action_points_state available/locked/expended), specialists, status_flags, HQ data (public supply and prisoner intel target), fort/weather and full objectives. facilities mirrors friendly/enemy public supply sources/hubs, airports, sanitized intel markers (no hq_id) and out-of-supply hubs; stragglers[] lists visible groups; ui_messages exposes only currently displayed native messages. Read-only, fixed-seat fog of war, available after finished or in your own deployment phase, never includes hidden enemy units. Optional bbox crops ALL per-hex layers/facilities/stragglers/forts/weather/notable/transport edges/requested overlays; totals/alerts/topbar/ui_messages are global. Optional overlays=['movement','supply'] adds cropped native tables. Every full response includes an opaque view_token for that exact snapshot bound to game/seat/scenario/scope, revision and public content (including transient ui_messages); it stores a bounded immutable baseline. Same revision with changed ui_messages therefore gets a different token and never overwrites the old baseline. Set delta=true and pass since_view_token from the prior response (keep bbox/overlays unchanged) to get only changed map cells, added/removed/changed notable entries, visible-object appeared/no_longer_visible/moved transitions, facility/transport/straggler/topbar changes and new token. A missing, evicted, wrong-context, different-scope or rewound baseline automatically returns a full snapshot with delta.applied=false and an explicit reason; nothing unchanged is silently guessed. Raw per-tile fields remain in uoc2_get_map(rich=true).",
        {
            "type": "object",
            "properties": {
                "bbox": {
                    "type": "array",
                    "items": {"type": "integer"},
                    "minItems": 4,
                    "maxItems": 4,
                    "description": "[u_min, v_min, u_max, v_max] inclusive; omit for the whole visible map.",
                },
                "overlays": {
                    "type": "array",
                    "items": {"type": "string", "enum": ["movement", "supply"]},
                    "uniqueItems": True,
                    "description": "Optional large native overlay tables. movement adds ZOC/Min-3/known-empty cells; supply adds normalized own and enemy supply views.",
                },
                "delta": {
                    "type": "boolean",
                    "default": False,
                    "description": "Request an explicit incremental response against an immutable stored snapshot for the same game/seat/scenario/scope with a non-rewound revision. Falls back to a full snapshot if baseline is invalid.",
                },
                "since_view_token": {
                    "type": "string",
                    "description": "Previously returned view_token to diff from. It identifies exact public content (not just revision), including transient UI messages. If omitted with delta=true, uses the most recent baseline for the same game/seat/scenario/scope. Send the NEW view_token next time.",
                },
            },
            "additionalProperties": False,
        },
    ),
    _tool(
        "uoc2_list_units",
        "On the agent's turn, list ONLY units visible to the agent's fixed seat: own units plus currently spotted enemies. Filter to friendly, enemy, or actionable units. Hidden enemy information is never serialized. Each unit has a raw native action_points code plus action_points_state (available/locked/expended per the manual); codes are not AP counts. Set compact=true for a lossless columnar table when listing many units.",
        {
            "type": "object",
            "properties": {
                "filter": {"type": "string", "enum": ["all", "friendly", "enemy", "actionable"], "default": "all"},
                "compact": COMPACT_SCHEMA_PROPERTY,
                "include_option_ids": OPTION_IDS_SCHEMA_PROPERTY,
            },
            "additionalProperties": False,
        },
    ),
    _tool(
        "uoc2_get_unit",
        "Get one visible unit's details, including specialists, supply, entrenchment, remaining movement, and action state. action_points is a raw native enum code, not a count; action_points_state gives the manual state available/locked/expended (native codes 0 and 1 both mean expended). Use unit IDs from uoc2_list_units.",
        {
            "type": "object",
            "properties": {"unit_id": {"type": "integer"}},
            "required": ["unit_id"],
            "additionalProperties": False,
        },
    ),
    _tool(
        "uoc2_unit_guidance",
        "PREFERRED per-unit decision view. Returns a short ranked shortlist for one friendly unit: attacks with player-language projected game forecasts (not guaranteed random outcomes) and up to `limit` meaningful move candidates instead of every reachable hex. Each move/attack action includes an opaque option_id bound to this game/seat/revision plus ext (true=extended, false=normal native route mode). Optionally pass goal_uv or goal_objective_id to rank moves; without a goal it ranks nearest candidates, so use get_unit_options for a complete destination list. Actions are legal now and can be submitted unchanged or as {option_id} to preview/execute/plan. Heuristic ranking, not an optimal plan. Set compact=true for lossless columnar lists (option_id survives encoding).",
        {
            "type": "object",
            "properties": {
                "unit_id": {"type": "integer"},
                "goal_uv": {"type": "array", "items": {"type": "integer"}, "minItems": 2, "maxItems": 2},
                "goal_objective_id": {"type": "integer"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 20, "default": 5},
                "compact": COMPACT_SCHEMA_PROPERTY,
                "include_option_ids": OPTION_IDS_SCHEMA_PROPERTY,
            },
            "required": ["unit_id"],
            "additionalProperties": False,
        },
    ),
    _tool(
        "uoc2_get_unit_options",
        "Fallback for complete ordinary-action enumeration. Prefer uoc2_unit_guidance for a shortlist; use this when you need every reachable destination. Both native route modes are compared: every move carries ext (true=extended, false=normal); identical routes are merged with also_legal_with, while different routes to the same destination remain separate choices. Every move/attack also carries an opaque option_id bound to this game/seat/revision; pass the option unchanged or as {option_id} to preview/execute/plan. Set compact=true for lossless columnar moves/attacks. Only returned actions are currently legal.",
        {
            "type": "object",
            "properties": {
                "unit_id": {"type": "integer"},
                "verbose": {"type": "boolean", "default": False, "description": "Include route length, distance and traffic on every move."},
                "compact": COMPACT_SCHEMA_PROPERTY,
                "include_option_ids": OPTION_IDS_SCHEMA_PROPERTY,
            },
            "required": ["unit_id"],
            "additionalProperties": False,
        },
    ),
    _tool(
        "uoc2_list_hqs",
        "List your friendly headquarters: on-map HQ details plus any HQ still enroute (status='enroute', delay, deployable_now, legal arrival positions). Also includes waiting enroute units.",
    ),
    _tool(
        "uoc2_get_hq_options",
        "Enumerate currently legal HQ actions and targets for one HQ: staff abilities, bridge/river operations, emergency supply, reorg/transfer, security unit creation if available, and free HQ relocation. For a friendly HQ still enroute, returns its legal enroute_hq actions (occupied HQ hexes filtered, filtered_out_positions reasons) instead of hq_not_found. Only legal actions return; each carries an opaque option_id bound to this game/seat/revision. Pass it unchanged or as {option_id} to preview/execute/plan. Optionally filter by kind and page with offset/limit; option_count is returned rows, matching_option_count filtered count, total_option_count unfiltered count. query_errors/option_status/empty_reason distinguish native query failure. For bridge_repair/bridge_destroy/bridge_create, uvt is the validated native integer triple [u,v,direction 0..2] converted from native bridge coordinates; submit it unchanged with option_id or direct action. Set compact=true for lossless columnar option lists.",
        {
            "type": "object",
            "properties": {
                "hq_id": {"type": "integer"},
                "kind": {"type": "string", "description": "Only return this action kind, e.g. security_unit, deploy, transfer, hq_move."},
                "offset": {"type": "integer", "minimum": 0, "default": 0},
                "limit": {"type": "integer", "minimum": 1, "maximum": 500},
                "compact": COMPACT_SCHEMA_PROPERTY,
                "include_option_ids": OPTION_IDS_SCHEMA_PROPERTY,
            },
            "required": ["hq_id"],
            "additionalProperties": False,
        },
    ),
    _tool(
        "uoc2_get_strategic_options",
        "Enumerate currently legal theater assets, cards and off-map deployments beyond ordinary unit/HQ actions: air/artillery/naval strikes, air supply, recon, precision bombing, naval landings/assaults, para/tactical airborne, all card actions, available security-unit actions, enroute HQ/unit arrivals, supply-truck placement/reorg, elite replacements, HQ upgrades, pending card rewards, and native Undo when available. Returns grouped ready-to-pass actions, inventories, visible enemy enroute schedule, top-bar supply and supply_network snapshot. Each returned option carries an opaque option_id bound to this game/seat/revision and can be submitted unchanged or as {option_id} to preview/execute/plan; IDs stay the same across filtering/paging/compact and expire on state change. enroute options omit visible occupied hexes and show filtered_out_positions reasons. Hidden enemy info remains filtered. option_counts_by_group and option_counts_by_kind are separate real-row counts; optionally filter by group/kind and page with offset/limit (has_more/next_offset). Only options are filtered/paged; inventories stay reference context. supply_network includes native hub/traffic ownership namespaces. Set compact=true for lossless columnar option/inventory lists.",
        {
            "type": "object",
            "properties": {
                "group": {
                    "type": "string",
                    "enum": ["theater_assets", "cards", "prepositioned", "security_unit", "enroute_hqs", "enroute_units", "undo"],
                    "description": "Only return options in this group. Inventory context is still included.",
                },
                "kind": {"type": "string", "description": "Only return options with this kind, e.g. enroute_hq, air_attack, play_card."},
                "offset": {"type": "integer", "minimum": 0, "default": 0},
                "limit": {"type": "integer", "minimum": 1, "maximum": 500},
                "compact": COMPACT_SCHEMA_PROPERTY,
                "include_option_ids": OPTION_IDS_SCHEMA_PROPERTY,
            },
            "additionalProperties": False,
        },
    ),
    _tool(
        "uoc2_get_map",
        "Read the complete allocated terrain, fort and owner for map hexes (on the agent's turn only). Includes default CLR clear tiles and SEA/COAST water as well as feature terrain; a missing tile is not inferred from sparse feature data. Omit bbox to get the whole map; this can be large, so prefer a bbox or use unit options for reachability. owner is the native numeric phase index; owner_faction is its decoded allies/axis label. Set rich=true to include the game's raw per-tile terrain fields plus top-level transport edges from the native VectorMap: roads, rail, rivers (minor/major/wadi/ridge/escarpment kinds) and functional bridges, each with from/to/direction/uvt. uv is [column, row].",
        {
            "type": "object",
            "properties": {
                "bbox": {
                    "type": "array",
                    "items": {"type": "integer"},
                    "minItems": 4,
                    "maxItems": 4,
                    "description": "[u_min, v_min, u_max, v_max] inclusive.",
                },
                "rich": {"type": "boolean", "default": False},
            },
            "additionalProperties": False,
        },
    ),
    _tool(
        "uoc2_get_support",
        "Read one seat-visible overlay or menu. naval returns gun coverage and expiry (turns_left includes now). "
        "hq_range requires own hq_id. hub/source require uv, optional side. bbox crops hex lists only. "
        "pool shows current and future replacements by HQ (optional hq_id). arrivals shows reinforcement sheets "
        "(optional unit_id). briefing returns scenario text.",
        {
            "type": "object",
            "properties": {
                "section": {"enum": ["naval", "hq_range", "hub", "source", "pool", "arrivals", "briefing"], "type": "string"},
                "hq_id": {"type": "integer"},
                "unit_id": {"type": "integer"},
                "uv": {"type": "array", "items": {"type": "integer"}, "minItems": 2, "maxItems": 2},
                "side": {"type": "string", "enum": ["friendly", "enemy"]},
                "bbox": {"type": "array", "items": {"type": "integer"}, "minItems": 4, "maxItems": 4},
            },
            "required": ["section"],
            "additionalProperties": False,
        },
    ),
    _tool(
        "uoc2_get_extra_info",
        "READ-ONLY supplement for seat-visible information not returned by ordinary options. include: map (infrastructure: supply hubs/sources, bridges, rivers-and-bridges, airports, intel markers); overlays (native weather, Movement View zoc/min_3/known-empty flags, own and enemy supply-view hex data); logistics (trucks now and upcoming turns, elite replacement pool; if this scenario has no native elite store, elite_store_deployable is null with elite_store_available=false and an explanatory note, NOT an error); topbar (theatre supply percent, trucks by turn, prestige); rewards (pending cards); hq_upgrades (HQ upgrade candidates); history; debrief (native final result/scoreboard when phase='finished', otherwise available:false). All subsets are read-only and remain readable after the game finishes. While a game is live, history is fog-safe: only the configured seat's own-phase records have details and opponent rows are redacted. After phase='finished', the same include=['history'] automatically returns the complete post-game replay of BOTH sides: every record the native HistoryProxy exposes for player actions across all turns, chronological turn/phase groups, row-level actor_faction, visibility='postgame_full', raw move routes and combat outcomes, mode='postgame_full_replay', fog_redacted=false. If native EndTurn.apply cleared the live terminal page after archiving it, MCP reopens that saved page through the native HistoryProxy and reports terminal_snapshot_reloaded_from_archive=true; no UI click is needed. The post-game result is NOT cut to the old 50 rows. Optional history_actor, history_turn, history_offset and history_limit filter or page it; pagination.next_offset resumes the same slice. This is read-only history data, not a native animation or a rebuilt save. An individual subsection failure is reported under errors without discarding successful sections. Executable actions live in uoc2_get_strategic_options and run with uoc2_preview_action / uoc2_execute_action / uoc2_execute_plan.",
        {
            "type": "object",
            "properties": {
                "include": {
                    "type": "array",
                    "items": {
                        "type": "string",
                        "enum": [
                            "map",
                            "overlays",
                            "logistics",
                            "topbar",
                            "rewards",
                            "hq_upgrades",
                            "history",
                            "debrief",
                        ],
                    },
                    "uniqueItems": True,
                },
                "history_actor": {"type": "string", "enum": ["allies", "axis"]},
                "history_turn": {"type": "integer", "minimum": 1},
                "history_offset": {"type": "integer", "minimum": 0, "default": 0},
                "history_limit": {"type": "integer", "minimum": 1, "maximum": 200},
            },
            "additionalProperties": False,
        },
    ),
    _tool(
        "uoc2_preview_action",
        "Revalidate one candidate action without changing the game. Accept the issued option unchanged, {option_id} alone, or a direct kind+arguments action. An option_id must belong to this game/seat/revision (wrong context/expiry/conflict errors are explicit). For move, reuse native route_to_data for the chosen ext mode (true=extended default, false=normal): returns route, mp_after, undoable, adjacent_attack_previews (target/loss/suppression/naval support), raw native action_points_after and canonical action_points_after_state (available/locked/expended per manual). action_points_after_native_state keeps the raw distinction (0 spent_or_unavailable, 1 conversion); both mean expended. Empty attack previews are not a guarantee of no attack. Other attacks return native projected odds (not a guaranteed outcome). Move also checks HQ and naval coverage. Paradrops and tactical naval assaults forecast against visible defenders. kind='set_trucks' uses SetTrucks.check_action and a detached supply draft (optional action.bbox crops changed cells): never executes, consumes trucks or changes revision. Strike outcomes still need result.target/observed_effect inspection.",
        {
            "type": "object",
            "properties": {"action": ACTION_SCHEMA},
            "required": ["action"],
            "additionalProperties": False,
        },
    ),
    _tool(
        "uoc2_execute_plan",
        "Execute a guarded sequence of 1–20 already-enumerated legal actions in one tool call. Steps may be issued option objects (including option_id), {option_id} references, or direct kind actions. If any step has option_id, ALL handles are resolved together against the plan's starting revision before step 1 (failure there executes nothing); the resulting plain native actions are then freshly validated by the game one at a time after each state change. The server evaluates guards internally from full native receipts, including action_record for friendly_step_loss/objective_change, then returns only compact per-step summaries (not action_record). unexpected_action_points compares manual AP states available/locked/expended, NOT raw enum codes: native ap_none(0) and ap_conv(1) are both expended and do not mismatch. move_outcome keeps raw codes plus both canonical states and native raw-state labels. Stops before remainder on action error, modal/non-agent turn, or requested guard. 'combat' includes ordinary combat, four HQ combat actions (pindown/set_piece_attack/suppressive_fire/assault_crossing), naval assaults and tactical attacks. Default guards: combat, unexpected_position, unexpected_action_points, new_enemy, new_intel_marker, friendly_step_loss, friendly_unit_lost, objective_change; optional any_hq_change. Summaries include real move_outcome, changed/new/lost IDs and intel_marker_changes. Returns executed prefix and next_step_index; never invents actions. Use expected_revision for starting state and plan_key for retry idempotency.",
        {
            "type": "object",
            "properties": {
                "steps": {"type": "array", "minItems": 1, "maxItems": 20, "items": ACTION_SCHEMA},
                "expected_revision": {"type": "string"},
                "plan_key": {"type": "string"},
                "stop_on": {
                    "type": "array",
                    "uniqueItems": True,
                    "items": {"type": "string", "enum": DEFAULT_STOP_ON + ["any_hq_change"]},
                    "default": DEFAULT_STOP_ON,
                },
            },
            "required": ["steps"],
            "additionalProperties": False,
        },
    ),
    _tool(
        "uoc2_get_events",
        "Read incremental semantic memory of this game bridge: move/combat/HQ/objective/turn_end events with event_id strictly greater than since_event_id (the boundary is EXCLUDED), each with event_id, summary, turn and revision. For incremental recall, use the event_cursor from turn_digest/execute_action. For paging, pass next_since_event_id from the previous page; do NOT feed cursor or last_id+1 back to continue paging. A page also returns returned_count, has_more, next_since_event_id, oldest/newest_available_event_id and a hint. cursor is the global high-water mark, not the page end. Only the latest 500 in-memory events survive until the game process closes.",
        {
            "type": "object",
            "properties": {
                "since_event_id": {"type": "integer", "minimum": 0, "default": 0},
                "limit": {"type": "integer", "minimum": 1, "maximum": 100, "default": 20},
            },
            "additionalProperties": False,
        },
    ),
    _tool(
        "uoc2_execute_action",
        "Execute ONE currently legal action using the game's own UI dispatcher/rules. Pass an issued option unchanged or an action containing its opaque option_id (bound to this game, seat and revision), or submit a direct kind+arguments action for compatibility. Default detail='summary' returns a slim receipt: receipt_id, action_type, summary, state_revision, changed units/HQ deltas, intel_marker_changes, move_outcome when moving, strike target reporting and animation status; the heavy native action_record/raw events/full newly-visible snapshots stay behind receipt_id. Use uoc2_get_action_detail(receipt_id) for the full already-visibility-filtered receipt, or detail='full' to get it immediately. A slim move still compares requested/actual endpoint, planned/observed MP/AP/undo hint; live retreat_route is visible-prefix filtered and carries only a redaction flag (never a count of hidden steps). Use expected_revision from your last read; revision_conflict means re-read. Reuse the same idempotency_key only for identical parameters; a key conflict is explicit.",
        {
            "type": "object",
            "properties": {
                "action": ACTION_SCHEMA,
                "expected_revision": {"type": "string"},
                "idempotency_key": {"type": "string"},
                "detail": {
                    "type": "string",
                    "enum": ["summary", "full"],
                    "default": "summary",
                    "description": "summary returns a decision-sized receipt and keeps the complete native result retrievable by receipt_id; full returns that complete filtered result immediately.",
                },
            },
            "required": ["action"],
            "additionalProperties": False,
        },
    ),
    _tool(
        "uoc2_get_action_detail",
        "Retrieve the full receipt previously saved by uoc2_execute_action in this game/bridge process, using receipt_id. The full record was captured from the native roll and already has fixed-seat visibility filtering applied (including live retreat-route prefix filtering). Detail stays bound to the issuing game instance and seat, so another seat/game returns receipt_context_mismatch. The cache keeps only the most recent 256 receipts; evicted entries return receipt_expired, unknown/restarted-bridge IDs return receipt_not_found. Summary already returned remains usable and is not deleted. Read-only; no action is executed.",
        {
            "type": "object",
            "properties": {
                "receipt_id": {"type": "string", "minLength": 1, "description": "Opaque receipt_id returned by execute_action."}
            },
            "required": ["receipt_id"],
            "additionalProperties": False,
        },
    ),
    _tool(
        "uoc2_check_end_turn",
        "READ ONLY. Call immediately before uoc2_end_turn. Refreshes your turn and returns only the current revision, deployable or blocked reinforcements, critical supply risks and HQ problems. Check arrivals_checked and hub_status_checked for incomplete information. Never ends the turn. Review issues and use the returned revision as expected_revision if ready to end.",
    ),
    _tool(
        "uoc2_end_turn",
        "First review uoc2_check_end_turn. Explicitly end the agent's turn. This call is the agent's confirmation to proceed even if units/abilities remain unused. It invokes the game's native turn coroutine and native hotseat handoff. After calling it, STOP acting and tell the human it is their turn; only the human may dismiss the Continue handoff dialog.",
        {
            "type": "object",
            "properties": {
                "expected_revision": {"type": "string"},
                "idempotency_key": {"type": "string"},
            },
            "additionalProperties": False,
        },
    ),
    _tool(
        "uoc2_wait_for_turn",
        "Server-side wait up to timeout_seconds for the agent's turn to become active. Returns the final status. Use once only if you intentionally want to wait after the human says they will finish; otherwise return control and let the human message you when ready.",
        {
            "type": "object",
            "properties": {"timeout_seconds": {"type": "number", "minimum": 0, "maximum": 50, "default": 20}},
            "additionalProperties": False,
        },
    ),
]


def _log(message: str) -> None:
    try:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y-%m-%d %H:%M:%S")
        with (LOG_DIR / "mcp.log").open("a", encoding="utf-8") as stream:
            stream.write(f"{stamp} {message}\n")
    except OSError:
        pass


def _apply_history_query(data: dict[str, Any], args: dict[str, Any]) -> dict[str, Any]:
    """Filter/page a post-game full replay after receiving it from the bridge.

    The bridge hot-reloads bridge/domain.py but bridge/bridge.py is loaded at
    game-process start.  Keeping paging in the stdio server lets a newly
    started MCP session page the existing finished game without requiring the
    game to be restarted.  No filtering happens for the live-game fog-safe
    history.
    """
    if not isinstance(data, dict):
        return data
    history = data.get("history")
    if not isinstance(history, dict) or not isinstance(history.get("records"), list):
        return data
    if history.get("mode") != "postgame_full_replay":
        return data

    all_records = history["records"]
    original_total = len(all_records)
    actor = args.get("history_actor")
    turn_value = args.get("history_turn")
    offset_value = args.get("history_offset", 0)
    limit_value = args.get("history_limit")
    if actor is not None:
        actor = str(actor)
        if actor not in {"allies", "axis"}:
            raise ValueError("history_actor must be 'allies' or 'axis'")
    turn: int | None = None
    if turn_value is not None:
        turn = int(turn_value)
        if turn < 1:
            raise ValueError("history_turn must be >= 1")
    offset = int(offset_value) if offset_value is not None else 0
    if offset < 0:
        raise ValueError("history_offset must be >= 0")
    limit: int | None = None
    if limit_value is not None:
        limit = int(limit_value)
        if not (1 <= limit <= 200):
            raise ValueError("history_limit must be between 1 and 200")

    matched = [
        row
        for row in all_records
        if (actor is None or row.get("actor_faction") == actor)
        and (turn is None or int(row.get("turn", 0)) == turn)
    ]
    end = offset + limit if limit is not None else None
    page = matched[offset:end]
    has_more = offset + len(page) < len(matched)
    next_offset = offset + len(page) if has_more else None

    # Groups mirror the returned page, not the unpaged aggregate.
    source_groups = {
        (int(group.get("turn", 0)), int(group.get("phase", 0))): group
        for group in history.get("groups", [])
        if isinstance(group, dict)
    }
    page_groups: list[dict[str, Any]] = []
    by_key: dict[tuple[int, int], dict[str, Any]] = {}
    for row in page:
        key = (int(row.get("turn", 0)), int(row.get("phase", 0)))
        group = by_key.get(key)
        if group is None:
            source = source_groups.get(key, {})
            group = {
                name: value
                for name, value in source.items()
                if name not in {"records", "record_count"}
            }
            group.setdefault("turn", key[0])
            group.setdefault("phase", key[1])
            group.setdefault(
                "actor_faction", row.get("actor_faction") or "unknown"
            )
            group["records"] = []
            by_key[key] = group
            page_groups.append(group)
        group["records"].append(row)
    for group in page_groups:
        group["record_count"] = len(group["records"])

    actor_counts: dict[str, int] = {}
    action_counts: dict[str, int] = {}
    for row in matched:
        actor_key = str(row.get("actor_faction") or "unknown")
        actor_counts[actor_key] = actor_counts.get(actor_key, 0) + 1
        record = row.get("record")
        action_key = (
            str(record.get("ar_type", "unknown"))
            if isinstance(record, dict)
            else "unknown"
        )
        action_counts[action_key] = action_counts.get(action_key, 0) + 1

    history["records"] = page
    history["groups"] = page_groups
    history["returned"] = len(page)
    history["total_records"] = len(matched)
    history["native_total_records"] = original_total
    history["complete"] = bool(
        len(page) == original_total
        and offset == 0
        and actor is None
        and turn is None
        and limit is None
    )
    history["actor_counts"] = actor_counts
    history["action_type_counts"] = action_counts
    if matched:
        history["turn_range"] = {
            "first": min(int(row.get("turn", 0)) for row in matched),
            "last": max(int(row.get("turn", 0)) for row in matched),
        }
    else:
        history["turn_range"] = None
    history["pagination"] = {
        "filters": {"actor": actor, "turn": turn},
        "offset": offset,
        "limit": limit,
        "returned": len(page),
        "matched_records": len(matched),
        "total_records": len(matched),
        "native_total_records": original_total,
        "has_more": has_more,
        "next_offset": next_offset,
        "next_call_hint": (
            "Repeat uoc2_get_extra_info with include=['history'] and "
            "history_offset=pagination.next_offset, keeping history_actor, "
            "history_turn and history_limit unchanged."
            if has_more
            else "No further matching records."
        ),
    }
    history["note"] = (
        "Post-game data replay filtered/paged by the caller. Records are the "
        "game's native HistoryProxy rows for both sides; actor_faction and "
        "visibility='postgame_full' identify each row. The response is only "
        "the matched slice shown in pagination, not a native animation."
    )
    return data


class MCPServer:
    def __init__(
        self,
        seat: str,
        auto_launch: bool,
        *,
        observe: bool = True,
        telemetry_root: Path | None = None,
    ) -> None:
        if seat not in {"axis", "allies"}:
            raise ValueError("seat must be 'axis' or 'allies'")
        self.seat = seat
        self.auto_launch = auto_launch
        self.game = GameClient(log=_log)
        self._shutdown = threading.Event()
        self.telemetry = (
            Telemetry(
                telemetry_root or (ROOT / "observations"),
                seat=seat,
                auto_launch=auto_launch,
            )
            if observe
            else None
        )

    def _error_payload(self, exc: BaseException) -> tuple[dict[str, Any], bool]:
        if isinstance(exc, (BridgeError, MCPUserError)):
            return (
                {"ok": False, "error": {"code": exc.code, "message": exc.message, "details": exc.details}},
                True,
            )
        if isinstance(exc, (ValueError, TypeError, KeyError)):
            return (
                {"ok": False, "error": {"code": "invalid_arguments", "message": str(exc), "details": {}}},
                True,
            )
        _log(f"unexpected tool error: {exc!r}\n{traceback.format_exc()}")
        return (
            {"ok": False, "error": {"code": "internal_error", "message": "Unexpected MCP server error. See MCP/logs/mcp.log.", "details": {}}},
            True,
        )

    def _rpc_game(self, method: str, params: dict[str, Any] | None = None, *, timeout: float = 30.0) -> Any:
        request = {"seat": self.seat, **(params or {})}

        def call() -> Any:
            return self.game.rpc(
                method,
                request,
                timeout=timeout,
                auto_launch=self.auto_launch,
            )

        def transient_self_turn(exc: BridgeError) -> bool:
            details = exc.details if isinstance(exc.details, dict) else {}
            return (
                exc.code == "not_your_turn"
                and details.get("phase") in {"handoff", "agent_animating"}
                and str(details.get("active_faction", "")) == self.seat
            )

        try:
            return call()
        except BridgeError as exc:
            if method in NON_RETRYABLE_RPC_METHODS or not transient_self_turn(exc):
                raise
            last_error = exc
            for _ in range(TRANSIENT_SELF_TURN_RETRY_ATTEMPTS):
                time.sleep(TRANSIENT_SELF_TURN_RETRY_DELAY_SECONDS)
                try:
                    status = self.game.rpc(
                        "status",
                        {"seat": self.seat},
                        timeout=10,
                        auto_launch=self.auto_launch,
                    )
                except Exception:
                    break
                if status.get("phase") in {"agent_turn", "agent_deployment", "finished"}:
                    try:
                        return call()
                    except BridgeError as retry_error:
                        if not transient_self_turn(retry_error):
                            raise
                        last_error = retry_error
            raise last_error

    def _wait_for_animation(self, payload: dict[str, Any], *, timeout: float = 15.0) -> dict[str, Any]:
        """Let the game render a native action animation before returning the tool result."""
        if not isinstance(payload, dict):
            return payload
        status = payload.get("status")
        if not isinstance(status, dict) or not status.get("animating"):
            return payload
        deadline = time.monotonic() + timeout
        completed = False
        while time.monotonic() < deadline:
            time.sleep(0.12)
            try:
                status = self._rpc_game("status", timeout=10)
            except Exception:
                break
            payload["status"] = status
            if not status.get("animating") and status.get("phase") not in {"agent_animating", "human_animating"}:
                completed = True
                break
        payload["animation_completed"] = completed
        if not completed:
            payload["animation_wait_timeout"] = True
        return payload

    def _execute_plan(self, args: dict[str, Any]) -> dict[str, Any]:
        steps = args.get("steps")
        if not isinstance(steps, list) or not (1 <= len(steps) <= 20):
            raise ValueError("steps must be an array containing 1–20 action objects")
        for index, step in enumerate(steps):
            if not isinstance(step, dict) or ("kind" not in step and "option_id" not in step):
                raise ValueError(f"steps[{index}] must be an action object containing kind or option_id")
        stop_on = args.get("stop_on", list(DEFAULT_STOP_ON))
        if not isinstance(stop_on, list) or any(name not in ALLOWED_STOP_ON for name in stop_on):
            raise ValueError(f"stop_on must be an array drawn from {sorted(ALLOWED_STOP_ON)}")
        plan_key = str(args.get("plan_key") or uuid.uuid4().hex)
        expected_revision = args.get("expected_revision")
        current_revision = str(expected_revision) if expected_revision is not None else None
        records: list[dict[str, Any]] = []
        executed = 0
        stopped_reason = None
        stopped_detail = None
        status: dict[str, Any] | None = None
        event_cursor = None
        replayed_steps = 0
        option_ids_resolved = 0
        resolved_steps = steps
        if any(
            isinstance(step, dict) and step.get("option_id") is not None for step in steps
        ):
            resolution_request: dict[str, Any] = {"steps": steps, "plan_key": plan_key}
            if current_revision is not None:
                resolution_request["expected_revision"] = current_revision
            try:
                preflight = self._rpc_game(
                    "resolve_plan_actions", resolution_request, timeout=30
                )
                resolved_steps = preflight.get("actions") if isinstance(preflight, dict) else None
                if not isinstance(resolved_steps, list) or len(resolved_steps) != len(steps):
                    raise BridgeError(
                        "invalid_bridge_response",
                        "The bridge did not return one resolved action per plan step.",
                        {"expected_steps": len(steps)},
                    )
                option_ids_resolved = int(preflight.get("resolved_option_count") or 0)
            except BridgeError as exc:
                details = exc.details if isinstance(exc.details, dict) else {}
                try:
                    failed_step = int(details.get("step", 0))
                except (TypeError, ValueError):
                    failed_step = 0
                return {
                    "plan_key": plan_key,
                    "total_steps": len(steps),
                    "executed_count": 0,
                    "next_step_index": 0,
                    "completed": False,
                    "stopped_reason": "action_error",
                    "stopped_detail": {
                        "step": failed_step,
                        "code": exc.code,
                        "message": exc.message,
                        "details": exc.details,
                        "during": "option_preflight_resolution",
                        "actions_executed": 0,
                    },
                    "steps": [],
                    "replayed_steps": 0,
                    "status": None,
                    "revision": current_revision,
                    "event_cursor": None,
                    "option_ids_resolved": 0,
                }
        for index, action in enumerate(resolved_steps):
            params: dict[str, Any] = {
                "action": action,
                "idempotency_key": f"{plan_key}:{index}",
                # The model sees only summarize_plan_step() below.  Guard
                # evaluation needs the native record (losses/objectives), so
                # request the full receipt only over the internal server-bridge
                # RPC and never copy it into the public plan response.
                "detail": "full",
            }
            if current_revision is not None:
                params["expected_revision"] = current_revision
            try:
                payload = self._rpc_game("execute_action", params, timeout=45)
                payload = self._wait_for_animation(payload)
            except BridgeError as exc:
                stopped_reason = "action_error"
                stopped_detail = {
                    "step": index,
                    "code": exc.code,
                    "message": exc.message,
                    "details": exc.details,
                }
                break
            result = payload["result"]
            status = payload.get("status")
            current_revision = payload.get("revision") or result.get("state_revision")
            replayed = bool(payload.get("replayed"))
            if replayed:
                replayed_steps += 1
            record = summarize_plan_step(result, self.seat)
            record["index"] = index
            record["replayed"] = replayed
            guard_error = None
            try:
                triggers = evaluate_stop_conditions(result, stop_on, self.seat)
            except ValueError as exc:
                # The native action already ran.  Preserve its summary and
                # report that the guard input was unusable rather than dropping
                # the executed prefix or silently continuing.
                triggers = []
                guard_error = str(exc)
                record["guard_error"] = guard_error
            if triggers:
                record["stop_conditions_triggered"] = triggers
            records.append(record)
            executed += 1
            event_cursor = payload.get("event_cursor", event_cursor)
            if guard_error is not None:
                stopped_reason = "guard_error"
                stopped_detail = {
                    "after_step": index,
                    "message": guard_error,
                    "actions_executed": executed,
                }
                break
            if triggers and index < len(steps) - 1:
                stopped_reason = "stop_condition"
                stopped_detail = {"after_step": index, "conditions": triggers}
                break
            if (
                isinstance(status, dict)
                and not status.get("can_act")
                and not status.get("finished")
                and index < len(steps) - 1
            ):
                stopped_reason = "not_agent_turn"
                stopped_detail = {"after_step": index, "phase": status.get("phase")}
                break
        return {
            "plan_key": plan_key,
            "total_steps": len(steps),
            "executed_count": executed,
            "next_step_index": executed,
            "completed": executed == len(steps),
            "stopped_reason": stopped_reason,
            "stopped_detail": stopped_detail,
            "steps": records,
            "replayed_steps": replayed_steps,
            "status": status,
            "revision": current_revision,
            "event_cursor": event_cursor,
            "option_ids_resolved": option_ids_resolved,
        }

    def call_tool(self, name: str, arguments: Any) -> dict[str, Any]:
        started = time.perf_counter()
        response = self._call_tool_unlogged(name, arguments)
        if self.telemetry is not None:
            try:
                duration_ms = (time.perf_counter() - started) * 1000.0
                self.telemetry.record_call(
                    name,
                    arguments if isinstance(arguments, dict) else {},
                    response,
                    duration_ms=duration_ms,
                )
            except Exception as exc:
                # Never let local telemetry failures affect a game tool call.
                _log(f"telemetry write failed: {exc!r}\n{traceback.format_exc()}")
        return response

    def _call_tool_unlogged(self, name: str, arguments: Any) -> dict[str, Any]:
        args = arguments if isinstance(arguments, dict) else {}
        try:
            if name == "uoc2_turn_digest":
                params = {}
                if args.get("since_event_id") is not None:
                    params["since_event_id"] = int(args["since_event_id"])
                data = self._rpc_game("turn_digest", params, timeout=45)
            elif name == "uoc2_check_end_turn":
                # Read through the existing seat-gated RPC, never the write path.
                brief = self._rpc_game("turn_brief", timeout=25)
                if not brief.get("can_act") or "end_turn_check" not in brief:
                    raise MCPUserError("review_unavailable", "End-turn review requires an active agent turn and current bridge.")
                data = brief["end_turn_check"]
            elif name == "uoc2_unit_guidance":
                params = {"unit_id": int(args["unit_id"]), "limit": int(args.get("limit", 5))}
                if args.get("goal_uv") is not None:
                    params["goal_uv"] = args["goal_uv"]
                if args.get("goal_objective_id") is not None:
                    params["goal_objective_id"] = int(args["goal_objective_id"])
                data = self._rpc_game("get_unit_guidance", params, timeout=45)
            elif name == "uoc2_get_events":
                data = self._rpc_game(
                    "get_events",
                    {
                        "since_event_id": int(args.get("since_event_id", 0)),
                        "limit": int(args.get("limit", 20)),
                    },
                )
            elif name == "uoc2_execute_plan":
                data = self._execute_plan(args)
            elif name == "uoc2_close_game_tips":
                data = self._rpc_game("close_game_tips", timeout=10)
            elif name == "uoc2_status":
                data = self._rpc_game("status", timeout=10)
            elif name == "uoc2_launch_game":
                session = self.game.ensure_connected(auto_launch=True)
                status = self._rpc_game("status", timeout=10)
                data = {"connected": True, "pid": session.get("pid"), "seat": self.seat,
                        "bridge_version": session.get("bridge_version"), "spectator": status.get("spectator")}
            elif name == "uoc2_turn_brief":
                data = self._rpc_game("turn_brief", timeout=25)
            elif name == "uoc2_list_units":
                data = self._rpc_game("list_units", {"filter": args.get("filter", "all")})
            elif name == "uoc2_get_unit":
                data = self._rpc_game("get_unit", {"unit_id": int(args["unit_id"])})
            elif name == "uoc2_get_unit_options":
                data = self._rpc_game(
                    "get_unit_options",
                    {"unit_id": int(args["unit_id"]), "verbose": bool(args.get("verbose", False))},
                    timeout=45,
                )
            elif name == "uoc2_list_hqs":
                data = self._rpc_game("list_hqs")
            elif name == "uoc2_get_hq_options":
                params = {"hq_id": int(args["hq_id"])}
                if args.get("kind") is not None:
                    params["kind"] = str(args["kind"])
                if args.get("offset") is not None:
                    params["offset"] = int(args["offset"])
                if args.get("limit") is not None:
                    params["limit"] = int(args["limit"])
                data = self._rpc_game("get_hq_options", params, timeout=45)
            elif name == "uoc2_get_strategic_options":
                params = {}
                for key in ("kind", "group"):
                    if args.get(key) is not None:
                        params[key] = str(args[key])
                for key in ("offset", "limit"):
                    if args.get(key) is not None:
                        params[key] = int(args[key])
                data = self._rpc_game("get_strategic_options", params, timeout=60)
            elif name == "uoc2_get_map":
                data = self._rpc_game(
                    "get_map",
                    {"bbox": args.get("bbox"), "rich": bool(args.get("rich", False))},
                    timeout=45,
                )
            elif name == "uoc2_get_situation":
                params = {"bbox": args.get("bbox")}
                if args.get("overlays") is not None:
                    params["overlays"] = args["overlays"]
                if args.get("since_view_token") is not None and not args.get("delta", False):
                    raise ValueError("since_view_token requires delta=true")
                if args.get("delta", False):
                    params["delta"] = True
                if args.get("since_view_token") is not None:
                    params["since_view_token"] = str(args["since_view_token"])
                data = self._rpc_game(
                    "get_situation",
                    params,
                    timeout=45,
                )
            elif name == "uoc2_get_support":
                params = {k: args[k] for k in ("section", "hq_id", "unit_id", "uv", "side", "bbox") if k in args}
                data = self._rpc_game("get_support", params, timeout=45)
            elif name == "uoc2_get_extra_info":
                data = self._rpc_game("get_extra_info", {"include": args.get("include")}, timeout=45)
                history_controls = any(
                    args.get(key) is not None
                    for key in (
                        "history_actor",
                        "history_turn",
                        "history_offset",
                        "history_limit",
                    )
                )
                include_arg = args.get("include")
                history_requested = (
                    include_arg is None
                    or include_arg == "history"
                    or (isinstance(include_arg, list) and "history" in include_arg)
                )
                if history_controls and not history_requested:
                    raise ValueError(
                        "history_actor/history_turn/history_offset/history_limit require include=['history']"
                    )
                if history_controls:
                    data = _apply_history_query(data, args)
            elif name == "uoc2_preview_action":
                data = self._rpc_game("preview_action", {"action": args["action"]}, timeout=30)
            elif name == "uoc2_execute_action":
                params: dict[str, Any] = {
                    "action": args["action"],
                    "idempotency_key": args.get("idempotency_key") or uuid.uuid4().hex,
                    "detail": str(args.get("detail", "summary")),
                }
                if args.get("expected_revision") is not None:
                    params["expected_revision"] = str(args["expected_revision"])
                data = self._rpc_game("execute_action", params, timeout=45)
                data = self._wait_for_animation(data)
            elif name == "uoc2_get_action_detail":
                data = self._rpc_game(
                    "get_action_detail",
                    {"receipt_id": str(args["receipt_id"])},
                    timeout=15,
                )
            elif name == "uoc2_end_turn":
                params = {"idempotency_key": args.get("idempotency_key") or uuid.uuid4().hex}
                if args.get("expected_revision") is not None:
                    params["expected_revision"] = str(args["expected_revision"])
                data = self._rpc_game("end_turn", params, timeout=50)
                # Wait for the canonical handoff if the bridge caught a
                # transient dialog before the turn actually changed hands.
                deadline = time.monotonic() + 20.0
                while (
                    isinstance(data, dict)
                    and isinstance(data.get("status"), dict)
                    and data["status"].get("active_faction") == self.seat
                    and not data["status"].get("finished")
                    and time.monotonic() < deadline
                ):
                    time.sleep(0.25)
                    status = self._rpc_game("status", timeout=10)
                    data["status"] = status
                    if status.get("active_faction") != self.seat or status.get("finished"):
                        data["handoff_visible"] = bool(
                            status.get("phase") == "handoff" and status.get("modal_open")
                        )
                        break
            elif name == "uoc2_wait_for_turn":
                seconds = float(args.get("timeout_seconds", 20))
                seconds = max(0.0, min(seconds, 50.0))
                deadline = time.monotonic() + seconds
                while True:
                    data = self._rpc_game("status", timeout=10)
                    if data.get("phase") == "agent_turn" or data.get("phase") == "finished":
                        break
                    if time.monotonic() >= deadline:
                        data = {**data, "timed_out": True}
                        break
                    time.sleep(min(0.5, max(0.0, deadline - time.monotonic())))
            else:
                raise ValueError(f"unknown tool: {name}")
            if name in COMPACT_TOOL_NAMES and args.get("include_option_ids") is False:
                data = _strip_option_ids(data)
            if name in COMPACT_TOOL_NAMES and args.get("compact") is True:
                # Presentation-only transformation after the bridge returned
                # the complete native data; no field is pruned or reordered.
                data = compact_data(data)
            payload = {"ok": True, "data": data}
            return {
                "content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False, separators=(",", ":"))}],
                "structuredContent": payload,
                "isError": False,
            }
        except BaseException as exc:
            payload, _is_user_error = self._error_payload(exc)
            return {
                "content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False, separators=(",", ":"))}],
                "structuredContent": payload,
                "isError": True,
            }

    def _handle(self, message: Any) -> dict[str, Any] | None:
        if not isinstance(message, dict):
            return {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid Request"}}
        request_id = message.get("id")
        method = message.get("method")
        params = message.get("params") or {}
        if method == "notifications/initialized" or (isinstance(method, str) and method.startswith("notifications/")):
            return None
        if method == "initialize":
            requested = params.get("protocolVersion")
            protocol = requested if requested in SUPPORTED_PROTOCOL_VERSIONS else DEFAULT_PROTOCOL_VERSION
            return {
                "jsonrpc": "2.0",
                "id": request_id,
                "result": {
                    "protocolVersion": protocol,
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": {"name": "uoc2-hotseat", "version": __version__},
                    "instructions": (
                        "Unity of Command 2 hotseat interface. Call uoc2_status first. Act only when can_act=true. "
                        "During your active turn the local spectator may move the camera and inspect visible units. Continue playing normally. "
                        "On your turn start with uoc2_turn_digest. For an individual unit prefer uoc2_unit_guidance "
                        "over full option dumps. Submit related actions with uoc2_execute_plan and a start revision, "
                        "let its guards stop on surprises, and use uoc2_execute_action for the next single decision. "
                        "Use uoc2_get_events with your last event_cursor for incremental memory; for paging use next_since_event_id, not cursor. "
                        "At turn start read since_last_turn in turn_digest: it is a seat-visible before/after report, not hidden opponent history. "
                        "Check supply_alerts even for units unable to act. Consecutive supply failures: 2nd loses AP and suppresses steps, 3rd suppresses all, 4th and later lose up to 3 steps each as stragglers or KIA. A depleted unit disappears. "
                        "Treat null newly_suppressed_by_supply as unknown and possible losses as unconfirmed. Check uoc2_get_hq_options for supply_emergency and uoc2_get_strategic_options for air_supply before ending the turn. "
                        "Use uoc2_get_situation for the integrated seat-visible layers (including independent visibility/FOW and the complete allocated terrain, including default CLR clear tiles and water), transport, facilities/stragglers, counters/objectives and current native UI messages; optionally request overlays=['movement','supply']. It returns an opaque view_token for that exact immutable public snapshot, including transient ui_messages; pass delta=true and since_view_token on later reads to receive only explicit changed cells/records. A changed snapshot (even at the same revision) gets a new token, while invalid baselines automatically return a new full snapshot. "
                        "Combat forecasts are projections, not guarantees. Large option lists can be narrowed by kind/group and paged with offset/limit. "
                        "Options carry opaque option_id handles bound to this game/seat/revision: you may pass an issued option unchanged or {option_id} alone; never carry an ID across a state change or seat. In uoc2_execute_plan all step option_ids are resolved together against the plan's starting revision before step 1, then each canonical action is natively revalidated. Plan guards evaluate full receipts internally while only compact summaries are returned. "
                        "uoc2_execute_action defaults to a slim receipt with receipt_id; retrieve full already-visibility-filtered native detail with uoc2_get_action_detail, and use detail='full' only when needed immediately. "
                        "Read logistics_alerts and command_alerts. A failed supply check or spent reserve may explain supply trouble. "
                        "Use strength for current suppression and missing strength. Only combat_losses.kia under each combat side counts confirmed KIA. Never count suppression or stragglers as KIA. "
                        "Before ending, call uoc2_check_end_turn. Review deployable units/HQs, supply risks and command gaps. Recheck after further actions. "
                        "Finish with uoc2_end_turn using expected_revision from the check. After phase='finished', board/history/debrief reads remain available but actions are disabled. "
                        "At that point uoc2_get_extra_info include=['history'] returns the complete post-game data replay for both sides, with optional history_turn/history_actor filters and history_limit/history_offset paging; while live, opponent history remains redacted. "
                        "When theater assets, cards or special insertions are relevant, call uoc2_get_strategic_options for their legal options. "
                        "Call uoc2_get_extra_info for map infrastructure, truck/elite pools, pending card rewards and HQ upgrade candidates; it is read-only. "
                        "The human plays their own seat in the native game window and dismisses the native hotseat handoff. "
                        "Never ask for raw game state or try to act during the human's turn."
                    ),
                },
            }
        if method == "ping":
            return {"jsonrpc": "2.0", "id": request_id, "result": {}}
        if method == "tools/list":
            return {"jsonrpc": "2.0", "id": request_id, "result": {"tools": TOOLS}}
        if method == "tools/call":
            if not isinstance(params, dict):
                return {"jsonrpc": "2.0", "id": request_id, "error": {"code": -32602, "message": "Invalid params"}}
            name = params.get("name")
            if name not in {tool["name"] for tool in TOOLS}:
                return {"jsonrpc": "2.0", "id": request_id, "error": {"code": -32602, "message": f"Unknown tool: {name!r}"}}
            return {"jsonrpc": "2.0", "id": request_id, "result": self.call_tool(name, params.get("arguments", {}))}
        if request_id is None:
            return None
        return {"jsonrpc": "2.0", "id": request_id, "error": {"code": -32601, "message": f"Method not found: {method!r}"}}

    def serve(self, stdin=None, stdout=None) -> int:
        in_stream = stdin or sys.stdin.buffer
        out_stream = stdout or sys.stdout.buffer
        _log(f"MCP server started version={__version__} seat={self.seat} auto_launch={self.auto_launch}")
        framing = "newline"
        while not self._shutdown.is_set():
            message = _read_message(in_stream)
            if message is None:
                break
            obj, detected = message
            framing = detected
            try:
                if isinstance(obj, list):
                    responses = [resp for item in obj if (resp := self._handle(item)) is not None]
                    response: Any = responses
                else:
                    response = self._handle(obj)
                if response is not None:
                    _write_message(out_stream, response, framing)
                    out_stream.flush()
            except Exception as exc:
                _log(f"server error: {exc!r}\n{traceback.format_exc()}")
                if isinstance(obj, dict) and "id" in obj:
                    _write_message(
                        out_stream,
                        {"jsonrpc": "2.0", "id": obj.get("id"), "error": {"code": -32603, "message": "Internal error"}},
                        framing,
                    )
                    out_stream.flush()
        _log("MCP server stopped")
        return 0


def _read_message(stream) -> tuple[Any, str] | None:
    while True:
        line = stream.readline()
        if not line:
            return None
        if not line.strip():
            continue
        if line.lower().startswith(b"content-length:"):
            length = int(line.split(b":", 1)[1].strip())
            while True:
                header = stream.readline()
                if not header or header in (b"\r\n", b"\n"):
                    break
            data = stream.read(length)
            return json.loads(data.decode("utf-8")), "content-length"
        return json.loads(line.decode("utf-8")), "newline"


def _write_message(stream, payload: Any, framing: str) -> None:
    data = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if framing == "content-length":
        stream.write(f"Content-Length: {len(data)}\r\n\r\n".encode("ascii") + data)
    else:
        stream.write(data + b"\n")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Unity of Command 2 hotseat MCP server")
    parser.add_argument("--seat", choices=["axis", "allies"], default=os.environ.get("UOC2_AGENT_SEAT", "axis"))
    parser.add_argument("--auto-launch", action="store_true")
    parser.add_argument("--no-observe", action="store_true", help="Disable structured play telemetry for this server process")
    parser.add_argument("--version", action="version", version=__version__)
    args = parser.parse_args(argv)
    server = MCPServer(seat=args.seat, auto_launch=args.auto_launch, observe=not args.no_observe)
    return server.serve()


if __name__ == "__main__":
    raise SystemExit(main())
