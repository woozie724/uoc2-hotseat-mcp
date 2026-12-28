"""Domain adapter over Unity of Command 2's in-process proxy objects.

Must run on the game's main thread. It uses the game's own view, validation,
prediction and action functions; it does not implement game rules itself.
"""

from __future__ import annotations

import json
import math
import ast
import copy
import hashlib
import hmac
import secrets
import weakref
from collections import OrderedDict, deque
from typing import Any


class DomainError(RuntimeError):
    def __init__(self, code: str, message: str, details: dict[str, Any] | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details or {}


_VIEW_CACHE: dict[tuple[int, str], Any] = {}


def _jsonable(value: Any, *, depth: int = 0) -> Any:
    """Convert only plain data; never stringify arbitrary game objects."""
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if hasattr(value, "tolist"):
        try:
            converted = value.tolist()
            if converted is not value:
                return _jsonable(converted, depth=depth)
        except (TypeError, ValueError):
            pass
    if hasattr(value, "item"):
        try:
            return _jsonable(value.item(), depth=depth)
        except (TypeError, ValueError):
            pass
    if depth < 5 and isinstance(value, (list, tuple, set, frozenset)):
        return [_jsonable(item, depth=depth + 1) for item in value]
    if depth < 5 and isinstance(value, dict):
        return {
            str(key): _jsonable(item, depth=depth + 1)
            for key, item in value.items()
        }
    if depth < 5 and hasattr(value, "__dict__"):
        return {
            str(key): _jsonable(item, depth=depth + 1)
            for key, item in vars(value).items()
            if not str(key).startswith("_")
        }
    return str(value)


# --- Opaque option handles (v0.5.0) ---------------------------------------
# These are lookup capabilities, not a second rules engine.  They bind one
# issued public option to the exact game object, fixed seat and revision; the
# resolved action is still matched/revalidated by the native methods.
_OPTION_REGISTRY: "OrderedDict[str, dict[str, Any]]" = OrderedDict()
_OPTION_KEY_INDEX: dict[str, str] = {}
_OPTION_ID_STATE = {"next": 100_000_000 + secrets.randbelow(800_000_000)}
_OPTION_REGISTRY_LIMIT = 20000


_GAME_INSTANCE_IDS: "OrderedDict[int, tuple[Any, str]]" = OrderedDict()


def _game_instance_token(game: Any) -> str | None:
    """Process-unique identity even if Python later reuses an object address."""
    if game is None:
        return None
    entry = _GAME_INSTANCE_IDS.get(id(game))
    if entry is not None and entry[0]() is game:
        _GAME_INSTANCE_IDS.move_to_end(id(game))
        return entry[1]
    # Random per-live-object token: stable while the object lives, but never
    # collides with a previous object whose address Python later reuses.
    token = "game_" + secrets.token_hex(12)
    try:
        reference: Any = weakref.ref(game)
    except TypeError:
        # A non-weakrefable test double (or exotic native object) falls back
        # to a strong reference; the production pure-Python Game is weakrefable.
        def reference(game: Any = game) -> Any:
            return game
    _GAME_INSTANCE_IDS[id(game)] = (reference, token)
    _GAME_INSTANCE_IDS.move_to_end(id(game))
    while len(_GAME_INSTANCE_IDS) > 32:
        _GAME_INSTANCE_IDS.popitem(last=False)
    return token


def _option_game_id(view: Any) -> str | None:
    return _game_instance_token(getattr(view, "_game", None))


def _canonical_option_action(option: dict[str, Any]) -> dict[str, Any] | None:
    kind = str(option.get("kind", "") or "")
    if kind == "move":
        return {
            "kind": "move",
            "unit_id": int(option["unit_id"]),
            "to": list(_edge_uv(option["to"])),
            "ext": _move_ext(option),
        }
    if kind == "combat":
        return {
            "kind": "combat",
            "unit_id": int(option["unit_id"]),
            "target_id": int(option["target_id"]),
        }
    if kind == "undo":
        return {"kind": "undo"}
    if kind in _HQ_ARG_FIELDS:
        return _normalise_hq_lookup(kind, option)
    if kind in _GLOBAL_ARG_FIELDS:
        return _normalise_special_lookup(kind, option)
    return None


def _issue_option_id(view: Any, seat: str, option: dict[str, Any]) -> str | None:
    """Attach a deterministic opaque handle stable for this game/seat/revision."""
    if not isinstance(option, dict):
        return None
    try:
        revision = _revision(view)
    except Exception:
        return None
    if _option_game_id(view) is None:
        return None
    try:
        action = _canonical_option_action(option)
    except Exception:
        action = None
    if action is None:
        return None
    context = {
        "game": _option_game_id(view),
        "seat": str(seat),
        "revision": revision,
        "action": action,
    }
    canonical = json.dumps(context, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    canonical_key = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    existing = _OPTION_KEY_INDEX.get(canonical_key)
    if existing is not None and existing in _OPTION_REGISTRY:
        option_id = existing
        _OPTION_REGISTRY.move_to_end(option_id)
    else:
        while len(_OPTION_REGISTRY) >= _OPTION_REGISTRY_LIMIT:
            old_id, old_entry = _OPTION_REGISTRY.popitem(last=False)
            old_key = old_entry.get("canonical_key")
            if _OPTION_KEY_INDEX.get(old_key) == old_id:
                _OPTION_KEY_INDEX.pop(old_key, None)
        # Short numeric handles tokenize far better than random hex; the
        # random process offset keeps them opaque and not enumerable from 1.
        option_id = "o" + str(_OPTION_ID_STATE["next"])
        _OPTION_ID_STATE["next"] += 1
        _OPTION_REGISTRY[option_id] = {**context, "canonical_key": canonical_key}
        _OPTION_KEY_INDEX[canonical_key] = option_id
    option["option_id"] = option_id
    return option_id


def _resolve_option_reference(view: Any, seat: str, action: dict[str, Any]) -> dict[str, Any]:
    """Resolve a bound option_id, failing closed on wrong context/old state."""
    if not isinstance(action, dict) or action.get("option_id") is None:
        return action
    option_id = str(action.get("option_id", ""))
    entry = _OPTION_REGISTRY.get(option_id)
    if entry is None:
        raise DomainError(
            "option_not_found",
            "This option_id was never issued by this bridge process or its bounded registry entry was evicted. Re-read options for a new ID.",
            {"option_id": option_id},
        )
    game_id = _option_game_id(view)
    if entry.get("game") != game_id or entry.get("seat") != str(seat):
        raise DomainError(
            "option_context_mismatch",
            "This option_id belongs to a different game instance or seat. Options cannot be reused across seats or games.",
            {
                "option_id": option_id,
                "reason": "game_or_seat_changed",
                "current_seat": str(seat),
            },
        )
    revision = _revision(view)
    if entry.get("revision") != revision:
        raise DomainError(
            "option_expired",
            "The board revision changed after this option_id was issued. Re-read the relevant options and choose from the new snapshot.",
            {
                "option_id": option_id,
                "reason": "revision_changed",
                "issued_revision": entry.get("revision"),
                "current_revision": revision,
            },
        )
    resolved = dict(entry.get("action") or {})
    declared_kind = action.get("kind")
    if declared_kind is not None and str(declared_kind) != resolved.get("kind"):
        raise DomainError(
            "option_payload_conflict",
            "The explicit kind disagrees with the action bound to this option_id.",
            {"option_id": option_id, "expected_kind": resolved.get("kind")},
        )
    for field, value in resolved.items():
        if field == "kind" or field not in action or action.get(field) is None:
            continue
        if _jsonable(action.get(field)) != _jsonable(value):
            raise DomainError(
                "option_payload_conflict",
                f"The explicit {field!r} disagrees with the action bound to this option_id. Pass the option unchanged or use option_id alone.",
                {"option_id": option_id, "field": field},
            )
    return resolved


def resolve_plan_actions(
    app: Any,
    seat: str,
    steps: list[dict[str, Any]],
    expected_revision: str | None = None,
) -> dict[str, Any]:
    """Resolve every option_id in a plan against one starting snapshot.

    The returned actions contain plain native arguments, not option_id handles.
    Each step is still matched and revalidated by the ordinary execute path
    after the previous step changes the board.  This preflight is deliberately
    all-or-nothing: a bad later handle is reported before any step runs.
    """
    _ctrl, view = _require_agent_turn(app, seat)
    if not isinstance(steps, list) or not steps:
        raise DomainError("invalid_argument", "steps must be a non-empty list of action objects.")
    revision = _revision(view)
    if expected_revision is not None and str(expected_revision) != revision:
        raise DomainError(
            "revision_conflict",
            "The game state changed since it was last read. Re-read options before starting a plan.",
            {"expected_revision": str(expected_revision), "current_revision": revision},
        )
    resolved: list[dict[str, Any]] = []
    option_count = 0
    for index, step in enumerate(steps):
        if not isinstance(step, dict) or (
            step.get("option_id") is None and "kind" not in step
        ):
            raise DomainError(
                "invalid_argument",
                f"steps[{index}] must be an action object containing option_id or kind.",
                {"step": index},
            )
        if step.get("option_id") is not None:
            try:
                action = _resolve_option_reference(view, seat, step)
            except DomainError as exc:
                details = dict(exc.details or {})
                details.update({"step": index, "plan_preflight": True, "actions_executed": 0})
                raise DomainError(exc.code, exc.message, details) from exc
            option_count += 1
            resolved.append(copy.deepcopy(action))
        else:
            # Direct actions retain their existing short-key compatibility.
            # No handle is rewritten or silently dropped here.
            resolved.append(copy.deepcopy(step))
    return {
        "revision": revision,
        "actions": resolved,
        "resolved_option_count": option_count,
    }


# --- Bounded full-receipt cache and slim default output (v0.5.0) -----------
_RECEIPT_REGISTRY: "OrderedDict[str, dict[str, Any]]" = OrderedDict()
_RECEIPT_EXPIRED: "OrderedDict[str, None]" = OrderedDict()
_RECEIPT_REGISTRY_LIMIT = 256
_RECEIPT_EXPIRED_LIMIT = 512


def _receipt_context(app: Any, seat: str) -> tuple[str | None, str]:
    ctrl = _world(app)
    game = getattr(getattr(ctrl, "game_proxy", None), "_game", None)
    return (_game_instance_token(game), str(seat))


def _store_full_receipt(app: Any, seat: str, result: dict[str, Any]) -> str:
    game_id, seat_value = _receipt_context(app, seat)
    receipt_id = "rcpt_" + secrets.token_hex(12)
    while len(_RECEIPT_REGISTRY) >= _RECEIPT_REGISTRY_LIMIT:
        old_id, _old_entry = _RECEIPT_REGISTRY.popitem(last=False)
        _RECEIPT_EXPIRED[old_id] = None
        _RECEIPT_EXPIRED.move_to_end(old_id)
        while len(_RECEIPT_EXPIRED) > _RECEIPT_EXPIRED_LIMIT:
            _RECEIPT_EXPIRED.popitem(last=False)
    _RECEIPT_REGISTRY[receipt_id] = {
        "game": game_id,
        "seat": seat_value,
        "stored_at_revision": result.get("state_revision"),
        "result": copy.deepcopy(result),
    }
    return receipt_id


def _slim_changed_units(changed: Any) -> list[dict[str, Any]]:
    """Keep visible before/after deltas but summarize bulky now_visible snapshots."""
    if not isinstance(changed, list):
        return []
    compact: list[dict[str, Any]] = []
    state_keys = (
        "uv",
        "steps",
        "steps_suppressed",
        "movement_remaining",
        "action_points",
        "action_points_state",
        "hq_defense",
        "entrenchment",
        "in_supply",
        "in_hq_range",
    )
    for item in changed:
        if not isinstance(item, dict):
            continue
        entry: dict[str, Any] = {}
        for key in ("id", "name", "faction"):
            if key in item:
                entry[key] = item[key]
        if item.get("removed_from_view_after_action"):
            entry["removed_from_view_after_action"] = True
        changes = item.get("changes")
        if isinstance(changes, dict) and changes:
            if set(changes) == {"now_visible"} and isinstance(changes["now_visible"], dict):
                state = changes["now_visible"]
                entry["changes"] = {
                    "now_visible": {
                        key: state[key] for key in state_keys if key in state
                    }
                }
            else:
                entry["changes"] = changes
        compact.append(entry)
    return compact


def _build_slim_receipt(full: dict[str, Any], receipt_id: str) -> dict[str, Any]:
    """Decision-facing receipt.  No historical fields are discarded from storage."""
    slim: dict[str, Any] = {
        "receipt_id": receipt_id,
        "detail": "summary",
        "detail_available": True,
        "detail_hint": (
            "Call uoc2_get_action_detail(receipt_id) in this bridge process for the full "
            "native action_record, complete diffs and raw change events. The cache keeps "
            f"the most recent {_RECEIPT_REGISTRY_LIMIT} receipts; eviction/restart returns receipt_not_found."
        ),
        "action_type": full.get("action_type"),
        "summary": full.get("summary") or "",
        "state_revision": full.get("state_revision"),
        "changed_units": _slim_changed_units(full.get("changed_units")),
        "changed_headquarters": full.get("changed_headquarters") or [],
        "intel_marker_changes": full.get("intel_marker_changes") or {"new": [], "no_longer_visible": []},
        "visualization": full.get("visualization"),
        "omitted_from_summary": ["action_record", "raw_events", "full_now_visible_snapshots"],
    }
    for key in (
        "move_outcome",
        "combat_losses",
        "naval_defense",
        "left_hq_range_unit_ids",
        "target",
        "target_name",
        "observed_effect",
        "outcome_note",
    ):
        if key in full:
            slim[key] = full[key]
    return slim


def get_action_detail(app: Any, seat: str, receipt_id: Any) -> dict[str, Any]:
    """Retrieve a full receipt issued by this bridge/game/seat, independent of turn."""
    rid = str(receipt_id or "")
    entry = _RECEIPT_REGISTRY.get(rid)
    if entry is None:
        expired = rid in _RECEIPT_EXPIRED
        raise DomainError(
            "receipt_expired" if expired else "receipt_not_found",
            (
                "This full receipt was evicted from the bounded receipt cache; only its already-returned summary remains available."
                if expired
                else "This receipt_id is unknown in the current bridge process (never issued, or the game/bridge restarted)."
            ),
            {
                "receipt_id": rid,
                "reason": "evicted_from_bounded_cache" if expired else "unknown_or_bridge_restarted",
            },
        )
    game_id, seat_value = _receipt_context(app, seat)
    if entry.get("game") != game_id or entry.get("seat") != seat_value:
        raise DomainError(
            "receipt_context_mismatch",
            "This receipt belongs to a different game instance or seat and cannot be read through this fixed-seat session.",
            {"receipt_id": rid, "reason": "game_or_seat_changed", "current_seat": seat_value},
        )
    _RECEIPT_REGISTRY.move_to_end(rid)
    return {
        "receipt_id": rid,
        "detail": "full",
        "stored_at_revision": entry.get("stored_at_revision"),
        "receipt": copy.deepcopy(entry["result"]),
    }


# --- State-scoped full baselines and explicit incremental situation diffs ---
_SITUATION_SECRET = secrets.token_bytes(32)
_SITUATION_BASELINES: "OrderedDict[str, dict[str, Any]]" = OrderedDict()
_SITUATION_EXPIRED: "OrderedDict[str, None]" = OrderedDict()
_SITUATION_BASELINE_LIMIT = 16
_SITUATION_EXPIRED_LIMIT = 64


def _canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def _situation_scope_signature(result: dict[str, Any]) -> str:
    return _canonical_json(
        {
            "bbox": (result.get("scope") or {}).get("bbox"),
            "overlays": sorted((result.get("overlays") or {}).get("requested") or []),
        }
    )


def _situation_context(view: Any, seat: str, result: dict[str, Any]) -> dict[str, Any]:
    return {
        "game": _option_game_id(view),
        "seat": str(seat),
        "scenario": str(result.get("scenario", "") or ""),
        "revision": str(result.get("revision", "")),
        "scope": _situation_scope_signature(result),
    }


def _situation_token(view: Any, seat: str, result: dict[str, Any]) -> str:
    # A revision is not a content version: transient UI messages (and other
    # visible fields) can change while the board revision stays equal.  Bind
    # the token to both context and the exact immutable public snapshot so a
    # later read can never overwrite the meaning of an earlier token.
    encoded = _canonical_json(
        {
            "context": _situation_context(view, seat, result),
            "snapshot_sha256": _situation_snapshot_digest(result),
        }
    )
    digest = hmac.new(_SITUATION_SECRET, encoded.encode("utf-8"), hashlib.sha256).hexdigest()[:24]
    return "view_" + digest


def _situation_snapshot_digest(result: dict[str, Any]) -> str:
    return hashlib.sha256(_canonical_json(result).encode("utf-8")).hexdigest()


def _invalidate_situation_baselines(app: Any, seat: str, *, reason: str) -> None:
    game_id, seat_value = _receipt_context(app, seat)
    for token in list(_SITUATION_BASELINES):
        entry = _SITUATION_BASELINES[token]
        if entry.get("game") == game_id and entry.get("seat") == seat_value:
            _SITUATION_BASELINES.pop(token, None)
            _SITUATION_EXPIRED[token] = None
            _SITUATION_EXPIRED.move_to_end(token)
    while len(_SITUATION_EXPIRED) > _SITUATION_EXPIRED_LIMIT:
        _SITUATION_EXPIRED.popitem(last=False)


def _remember_situation_baseline(
    view: Any, seat: str, result: dict[str, Any], token: str | None = None
) -> str:
    token = token or _situation_token(view, seat, result)
    context = _situation_context(view, seat, result)
    digest = _situation_snapshot_digest(result)
    if token in _SITUATION_BASELINES:
        existing = _SITUATION_BASELINES[token]
        if existing.get("snapshot_sha256") != digest or any(
            existing.get(key) != context[key] for key in ("game", "seat", "scenario", "scope", "revision")
        ):
            raise DomainError(
                "situation_token_collision",
                "The situation snapshot token collided with a different immutable snapshot; reread without delta is required.",
                {"view_token": token},
            )
        _SITUATION_EXPIRED.pop(token, None)
        _SITUATION_BASELINES.move_to_end(token)
        return token
    while len(_SITUATION_BASELINES) >= _SITUATION_BASELINE_LIMIT:
        old_token, _old_entry = _SITUATION_BASELINES.popitem(last=False)
        _SITUATION_EXPIRED[old_token] = None
        _SITUATION_EXPIRED.move_to_end(old_token)
        while len(_SITUATION_EXPIRED) > _SITUATION_EXPIRED_LIMIT:
            _SITUATION_EXPIRED.popitem(last=False)
    _SITUATION_EXPIRED.pop(token, None)
    _SITUATION_BASELINES[token] = {
        **context,
        "token": token,
        "snapshot_sha256": digest,
        # Never overwrite an existing slot.  Keep a private copy so decorating
        # a full response or mutating a caller object cannot change the base.
        "result": copy.deepcopy(result),
    }
    return token


def _revision_triplet(value: Any) -> tuple[int, int, int] | None:
    try:
        parts = str(value).split(":")
        if len(parts) != 3:
            return None
        return int(parts[0]), int(parts[1]), int(parts[2])
    except (TypeError, ValueError):
        return None


def _latest_situation_baseline(view: Any, seat: str, result: dict[str, Any]) -> dict[str, Any] | None:
    context = _situation_context(view, seat, result)
    for entry in reversed(_SITUATION_BASELINES.values()):
        if all(entry.get(key) == context[key] for key in ("game", "seat", "scenario", "scope")):
            return entry
    return None


def _diff_records(
    old_items: Any,
    new_items: Any,
    key_fn: Any,
) -> dict[str, list[Any]]:
    """Diff two record arrays by stable key, returning new values for adds/changes."""
    old_items = old_items if isinstance(old_items, list) else []
    new_items = new_items if isinstance(new_items, list) else []
    try:
        old_map = {str(key_fn(item)): item for item in old_items}
        new_map = {str(key_fn(item)): item for item in new_items}
    except Exception:
        return (
            {"added": new_items, "removed": [], "changed": []}
            if _canonical_json(old_items) != _canonical_json(new_items)
            else {"added": [], "removed": [], "changed": []}
        )
    added = [new_map[key] for key in new_map if key not in old_map]
    removed = [old_map[key] for key in old_map if key not in new_map]
    changed = [
        new_map[key]
        for key in new_map
        if key in old_map and _canonical_json(old_map[key]) != _canonical_json(new_map[key])
    ]
    return {"added": added, "removed": removed, "changed": changed}


def _diff_entities(previous: dict[str, Any], current: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    def entities(situation: dict[str, Any]) -> dict[tuple[str, int], dict[str, Any]]:
        found: dict[tuple[str, int], dict[str, Any]] = {}
        for entry in situation.get("notable_hexes") or []:
            uv = list(entry.get("uv") or [])
            for key in ("friendly_units", "visible_enemy_units"):
                for unit in entry.get(key) or []:
                    found[("unit", int(unit["id"]))] = {
                        "kind": "unit", "id": int(unit["id"]), "name": unit.get("name"),
                        "faction": unit.get("faction"), "side": unit.get("side"), "uv": uv,
                    }
            for key in ("friendly_hqs", "visible_enemy_hqs"):
                for hq in entry.get(key) or []:
                    found[("hq", int(hq["id"]))] = {
                        "kind": "hq", "id": int(hq["id"]), "name": hq.get("name"),
                        "faction": hq.get("faction"), "side": "friendly" if key == "friendly_hqs" else "visible_enemy",
                        "uv": uv,
                    }
        return found

    old_entities = entities(previous)
    new_entities = entities(current)
    appeared = [new_entities[key] for key in new_entities if key not in old_entities]
    vanished = []
    moved = []
    for key, old in old_entities.items():
        new = new_entities.get(key)
        if new is None:
            vanished.append({**old, "last_known_uv": old.get("uv"), "uv": None})
        elif new.get("uv") != old.get("uv"):
            moved.append({"kind": key[0], "id": key[1], "from": old.get("uv"), "to": new.get("uv")})
    return {"appeared": appeared, "no_longer_visible": vanished, "moved": moved}


def _diff_facilities(previous: dict[str, Any], current: dict[str, Any]) -> dict[str, Any]:
    old = previous.get("facilities") or {}
    new = current.get("facilities") or {}
    out: dict[str, Any] = {}

    def facility_key(name: str) -> Any:
        if name in {"intel_markers"}:
            return lambda item: (item.get("uv") if isinstance(item, dict) else item)
        if name in {"stragglers"}:
            return lambda item: (
                item.get("uv"), item.get("faction"), item.get("nationality"), item.get("equipment")
            )

        def key(item: Any) -> Any:
            if isinstance(item, dict):
                if "id" in item:
                    return ("id", item.get("id"))
                if "uv" in item:
                    return ("uv", item.get("uv"))
            return _canonical_json(item)

        return key

    for name in sorted(set(old) | set(new)):
        old_value, new_value = old.get(name), new.get(name)
        if _canonical_json(old_value) == _canonical_json(new_value):
            continue
        if isinstance(old_value, list) and isinstance(new_value, list):
            delta = _diff_records(old_value, new_value, facility_key(name))
            if delta["added"] or delta["removed"] or delta["changed"]:
                out[name] = delta
            else:
                out[name] = {"from": old_value, "to": new_value}
        else:
            out[name] = {"from": old_value, "to": new_value}
    return out


def _diff_situation(previous: dict[str, Any], current: dict[str, Any]) -> dict[str, Any]:
    """Explicit incremental view: only changed cells/records, never hidden inference."""
    changes: dict[str, Any] = {}
    layer_names = (
        "terrain", "control", "forces", "visibility", "roads", "rail", "rivers",
        "bridges", "forts", "weather", "facilities",
    )
    old_rows = {int(row["v"]): row for row in previous.get("map_layers") or []}
    new_rows = {int(row["v"]): row for row in current.get("map_layers") or []}
    u_range = (current.get("scope") or {}).get("u_range") or [0]
    u_origin = int(u_range[0]) if u_range else 0
    cell_changes: list[dict[str, Any]] = []
    for v in sorted(set(old_rows) | set(new_rows)):
        old_row, new_row = old_rows.get(v, {}), new_rows.get(v, {})
        for u in sorted(set(range(len(old_row.get("terrain", "")))) | set(range(len(new_row.get("terrain", ""))))):
            fields: dict[str, Any] = {}
            for name in layer_names:
                old_value = old_row.get(name, "")[u] if u < len(old_row.get(name, "")) else None
                new_value = new_row.get(name, "")[u] if u < len(new_row.get(name, "")) else None
                if old_value != new_value:
                    fields[name] = {"from": old_value, "to": new_value}
            if fields:
                cell_changes.append({"uv": [u_origin + u, v], "fields": fields})
    if cell_changes:
        changes["map_cells"] = cell_changes

    old_transport, new_transport = previous.get("transport") or {}, current.get("transport") or {}
    transport_changes: dict[str, Any] = {}
    for network in ("roads", "rail", "rivers", "functional_bridges"):
        delta = _diff_records(
            old_transport.get(network), new_transport.get(network), lambda item: _canonical_json(item)
        )
        if delta["added"] or delta["removed"] or delta["changed"]:
            transport_changes[network] = delta
    if _canonical_json(old_transport.get("available")) != _canonical_json(new_transport.get("available")):
        transport_changes["available"] = {
            "from": old_transport.get("available"), "to": new_transport.get("available")
        }
    if _canonical_json(old_transport.get("counts")) != _canonical_json(new_transport.get("counts")):
        transport_changes["counts"] = new_transport.get("counts")
    if transport_changes:
        changes["transport"] = transport_changes

    old_hex = {_canonical_json(entry.get("uv")): entry for entry in previous.get("notable_hexes") or []}
    new_hex = {_canonical_json(entry.get("uv")): entry for entry in current.get("notable_hexes") or []}
    notable = {
        "added": [new_hex[key] for key in new_hex if key not in old_hex],
        "removed": [old_hex[key].get("uv") for key in old_hex if key not in new_hex],
        "changed": [
            new_hex[key]
            for key in new_hex
            if key in old_hex and _canonical_json(old_hex[key]) != _canonical_json(new_hex[key])
        ],
    }
    if any(notable.values()):
        changes["notable_hexes"] = notable
    transitions = _diff_entities(previous, current)
    if any(transitions.values()):
        changes["visibility_changes"] = transitions

    for name, key_fn in (
        ("forts", lambda item: _canonical_json(item.get("uv"))),
        ("weather", lambda item: _canonical_json(item.get("uv"))),
        (
            "stragglers",
            lambda item: _canonical_json(
                [item.get("uv"), item.get("faction"), item.get("nationality"), item.get("equipment")]
            ),
        ),
    ):
        delta = _diff_records(previous.get(name), current.get(name), key_fn)
        if delta["added"] or delta["removed"] or delta["changed"]:
            changes[name] = delta

    facility_changes = _diff_facilities(previous, current)
    if facility_changes:
        changes["facilities"] = facility_changes

    old_overlays, new_overlays = previous.get("overlays") or {}, current.get("overlays") or {}
    overlay_changes: dict[str, Any] = {}
    for key in sorted(set(old_overlays) | set(new_overlays)):
        if _canonical_json(old_overlays.get(key)) != _canonical_json(new_overlays.get(key)):
            overlay_changes[key] = new_overlays.get(key)
    if overlay_changes:
        changes["overlays"] = overlay_changes

    for name in ("ui_messages", "topbar", "totals", "alerts"):
        if _canonical_json(previous.get(name)) != _canonical_json(current.get(name)):
            changes[name] = current.get(name)
    if previous.get("visibility_available") != current.get("visibility_available"):
        changes["visibility_available"] = {
            "from": previous.get("visibility_available"),
            "to": current.get("visibility_available"),
        }
    for name in ("phase", "can_act", "finished"):
        if previous.get(name) != current.get(name):
            changes.setdefault("status", {})[name] = {"from": previous.get(name), "to": current.get(name)}
    return changes


def _situation_delta_response(
    full: dict[str, Any],
    *,
    base_entry: dict[str, Any],
    token: str,
    changes: dict[str, Any],
) -> dict[str, Any]:
    base = base_entry["result"]
    changed_names = sorted(changes)
    count_bits: list[str] = []
    counted_sections: set[str] = set()
    if "map_cells" in changes:
        counted_sections.add("map_cells")
        count_bits.append(f"{len(changes['map_cells'])} map tile(s)")
    if "notable_hexes" in changes:
        counted_sections.add("notable_hexes")
        n = changes["notable_hexes"]
        count_bits.append(
            f"notable +{len(n['added'])}/-{len(n['removed'])}/~{len(n['changed'])}"
        )
    if "visibility_changes" in changes:
        counted_sections.add("visibility_changes")
        v = changes["visibility_changes"]
        count_bits.append(
            f"visible objects +{len(v['appeared'])}/-{len(v['no_longer_visible'])} moved {len(v['moved'])}"
        )
    if count_bits:
        summary = "Visible changes: " + ", ".join(count_bits) + "."
        extra_sections = [name for name in changed_names if name not in counted_sections]
        if extra_sections:
            summary += " Other changed sections: " + ", ".join(extra_sections) + "."
    elif changed_names:
        summary = f"{len(changed_names)} section(s) changed: {', '.join(changed_names)}."
    else:
        summary = "No seat-visible state changed in this scope."
    response = {
        "read_only": True,
        "seat": full.get("seat"),
        "revision": full.get("revision"),
        "turn": full.get("turn"),
        "date": full.get("date"),
        "scenario": full.get("scenario"),
        "phase": full.get("phase"),
        "can_act": full.get("can_act"),
        "finished": full.get("finished"),
        "scope": full.get("scope"),
        "mode": "delta",
        "view_token": token,
        "base_view_token": base_entry.get("token"),
        "base_revision": base.get("revision"),
        "delta": {
            "requested": True,
            "applied": True,
            "changed": bool(changes),
            "summary": summary,
            "changes": changes,
            "changed_sections": changed_names,
            "base_view_token": base_entry.get("token"),
            "base_revision": base.get("revision"),
            "current_view_token": token,
            "current_revision": full.get("revision"),
        },
        "notes": [
            "This delta is computed from two seat-visible snapshots of the same game/seat/scenario/scope.",
            "Patch map cells by uv/field; notable added/changed entries are new full records, removed entries are uv only.",
            "visibility_changes.no_longer_visible means observation was lost, not that a unit was destroyed.",
            "Unchanged fields are omitted. Send view_token from this response as since_view_token, keep bbox/overlays unchanged.",
        ],
    }
    return response


def _world(app: Any) -> Any:
    ctrl = getattr(getattr(app, "ctrl", None), "world_ctrl", None)
    if ctrl is None or getattr(ctrl, "game_proxy", None) is None:
        raise DomainError("no_game", "No game world is active. Start or load a hotseat game first.")
    return ctrl


def _view(ui_proxy: Any, seat: str) -> Any:
    game = ui_proxy._game
    turn_seq = tuple(ui_proxy.turn_seq or ())
    if seat not in turn_seq:
        raise DomainError(
            "invalid_seat",
            f"The configured agent seat {seat!r} is not a playable faction in this game.",
            {"playable_factions": list(turn_seq), "configured_seat": seat},
        )
    key = (id(game), seat)
    proxy = _VIEW_CACHE.get(key)
    if proxy is None:
        if len(_VIEW_CACHE) > 16:
            _VIEW_CACHE.clear()
        proxy = type(ui_proxy)(
            game,
            viewer_id=turn_seq.index(seat),
            visibility="faction",
            history_mode=False,
            has_ui=False,
        )
        _VIEW_CACHE[key] = proxy
    return proxy


def _ui_modal_open(app: Any) -> bool:
    try:
        return getattr(app.sys, "_UISystem__modal_window", None) is not None
    except Exception:
        return False


def get_status(app: Any, seat: str) -> dict[str, Any]:
    ctrl = getattr(getattr(app, "ctrl", None), "world_ctrl", None)
    if ctrl is None or getattr(ctrl, "game_proxy", None) is None:
        return {
            "in_game": False,
            "phase": "menu",
            "seat": seat,
            "can_act": False,
            "notice": "The game is not currently in a loaded scenario.",
        }
    ui = ctrl.game_proxy
    try:
        view = _view(ui, seat)
    except DomainError as exc:
        return {
            "in_game": True,
            "phase": "seat_error",
            "seat": seat,
            "can_act": False,
            "error": {"code": exc.code, "message": exc.message, **exc.details},
        }
    world_state = str(getattr(ctrl, "state", ""))
    animating = world_state.endswith(".animation")
    modal = _ui_modal_open(app)
    finished = bool(view.is_game_finished())
    deployment = bool(view.is_in_deployment_phase())
    agent_is_phasing = bool(view.is_viewer_phasing())
    active_faction = str(view.phasing_faction)

    if finished:
        phase = "finished"
        owner = "none"
    elif animating:
        # The game's native action animation state lock. The action is already
        # applied, but playback/its callback is still running.
        phase = "agent_animating" if agent_is_phasing else "human_animating"
        owner = "agent" if agent_is_phasing else "human"
    elif world_state not in {"active.phasing", "active.deployment"}:
        phase = "handoff"
        owner = "handoff"
    elif modal:
        # A briefing, reminder, HQ-upgrade prompt or another native modal can
        # sit on top of an otherwise active phase. Do not call that a hotseat
        # handoff unless the world state is actually a turn transition.
        if agent_is_phasing:
            phase = "needs_human_modal"
            owner = "agent"
        else:
            phase = "human_turn"
            owner = "human"
    elif deployment:
        phase = "agent_deployment" if agent_is_phasing else "human_deployment"
        owner = "agent" if agent_is_phasing else "human"
    elif agent_is_phasing:
        phase = "agent_turn"
        owner = "agent"
    else:
        phase = "human_turn"
        owner = "human"

    # Deployment/preparation actions are not implemented yet.  Do not report
    # can_act=True for a phase whose action entry points would immediately
    # reject every command.  Board reads remain possible in the agent's own
    # deployment phase (see _require_agent_turn(..., allow_finished=True)).
    can_act = phase == "agent_turn"
    can_read = finished or (agent_is_phasing and not animating and not modal)
    result: dict[str, Any] = {
        "in_game": True,
        "phase": phase,
        "owner": owner,
        "seat": seat,
        "active_faction": active_faction,
        "turn": int(view.turn),
        "phase_index": int(view.phase),
        "turn_limit": int(view.num_turns),
        "hotseat": bool(view.hotseat),
        "deployment": deployment,
        "finished": finished,
        "can_act": can_act,
        "can_read": can_read,
        "capabilities": {
            "normal_actions": can_act,
            "deployment_actions": False,
            "end_deployment": False,
            "board_reads": can_read,
        },
        "animating": animating,
        "ui_state": world_state,
        "modal_open": modal,
        "revision": _revision(view) if (can_act or (deployment and agent_is_phasing) or finished) else None,
    }
    if phase == "agent_turn":
        result["notice"] = "Your turn. Query units/HQs and submit actions, then end the turn when done."
    elif phase == "agent_animating":
        result["notice"] = "The game is playing the native animation for your last action. Wait for playback to finish."
    elif phase == "human_animating":
        result["notice"] = "The human side is playing a native game animation."
    elif phase == "needs_human_modal":
        result["notice"] = (
            "A native game dialog is blocking an otherwise active turn of yours "
            "(for example a scenario briefing, tutorial, reminder or upgrade prompt). "
            "The human must handle it in the game window; do not try to dismiss it through MCP."
        )
    elif phase == "handoff":
        result["notice"] = (
            "The native hotseat handoff is on screen. The human must press Continue "
            "in the game window; do not try to act or dismiss it through MCP."
        )
    elif phase == "human_turn":
        result["notice"] = (
            "The human player's turn. Board details are intentionally hidden. "
            "Wait until they finish and the native handoff returns the turn to you."
        )
    elif phase == "agent_deployment":
        result["notice"] = (
            "Your deployment/preparation phase is active. Read-only board queries are allowed, "
            "but this MCP version does not implement deployment actions, purchasing, reorganization "
            "or ending deployment; normal actions are disabled."
        )
    elif phase == "human_deployment":
        result["notice"] = "The human player is in their deployment phase."
    elif phase == "finished":
        result["notice"] = (
            "The game has finished. Read-only board, history, debrief and score queries "
            "remain available; actions are disabled."
        )
    else:
        result["notice"] = "The configured agent seat is not valid for this game."
    return result


def _require_agent_turn(app: Any, seat: str, *, allow_finished: bool = False) -> tuple[Any, Any]:
    ctrl = _world(app)
    view = _view(ctrl.game_proxy, seat)
    status = get_status(app, seat)
    # ``finished`` is not the human player's turn: the board is frozen and can
    # no longer change. Pure reads may inspect that final position.  The same
    # read-only flag lets pure reads inspect the agent's own deployment phase;
    # actions and action enumerators do not pass this flag and are rejected.
    readable_phase = bool(
        allow_finished
        and (status.get("finished") or status.get("phase") == "agent_deployment")
    )
    if status["phase"] == "agent_deployment":
        if allow_finished:
            return ctrl, view
        details = {
            key: status.get(key)
            for key in (
                "phase",
                "turn",
                "active_faction",
                "seat",
                "notice",
                "ui_state",
                "animating",
                "modal_open",
                "capabilities",
            )
        }
        raise DomainError(
            "deployment_unsupported",
            "This MCP version supports read-only board queries during your deployment/preparation phase, "
            "but does not implement deployment actions, purchasing, reorganization, or ending deployment.",
            details,
        )
    if not status["can_act"] and not readable_phase:
        details = {
            key: status.get(key)
            for key in (
                "phase",
                "turn",
                "active_faction",
                "seat",
                "notice",
                "ui_state",
                "animating",
                "modal_open",
            )
        }
        raise DomainError("not_your_turn", status.get("notice", "It is not your turn."), details)
    if status["can_act"]:
        _capture_supply_start(ctrl.game_proxy, view)
    return ctrl, view


def _revision(view: Any) -> str:
    # A view proxy keeps its own last_action_object. Reads happen through our
    # private view while writes go through the controller's UI proxy, so read
    # the canonical action ordinal from the shared game object instead.
    ordinal = int(getattr(getattr(view, "_game", None), "ar_ord", 0) or 0)
    return f"{int(view.turn)}:{int(view.phase)}:{ordinal}"


def _loc(app: Any, key: Any) -> str | None:
    if not key:
        return None
    try:
        text = app.locale.get(str(key))
    except Exception:
        text = None
    if text:
        return str(text)
    return str(key)


# Fixed-seat observations captured when the agent ends its turn.  The next
# turn compares against this in-process baseline: only information that was
# visible to this seat at each endpoint can appear in the report.  Nothing is
# persisted to disk and nothing is read from the redacted opponent history.
_TURN_BASELINES: dict[tuple[int, str], dict[str, Any]] = {}
_TURN_BASELINE_LIMIT = 8

# The UI already computed these changes for the incoming hotseat player.
# Keep only own supply facts before the first action replaces the UI receipt.
_SUPPLY_START: OrderedDict[tuple, dict[int, dict[str, Any]]] = OrderedDict()


def _supply_key(view: Any) -> tuple:
    return (_option_game_id(view), str(view.view_faction), int(view.turn), int(view.phase))


def _strength_counts(unit: Any) -> tuple[int, int]:
    """Active and total strength, counting each specialist as one step."""
    specs = getattr(unit, "specs", None) or ()
    return (
        int(unit.act_st) + sum(bool(spec.active) for spec in specs),
        int(unit.act_st) + int(unit.sup_st) + len(specs),
    )


def _strength_breakdown(unit: Any) -> dict[str, int]:
    """A gap to full strength may predate the scenario. It is not a KIA count."""
    active, total = _strength_counts(unit)
    regular = int(unit.act_st) + int(unit.sup_st)
    return {
        "active": int(unit.act_st),
        "suppressed": int(unit.sup_st),
        "understrength": max(0, int(unit.max_st) - regular),
        "specialists_active": active - int(unit.act_st),
        "specialists_suppressed": total - regular - (active - int(unit.act_st)),
    }


def _capture_supply_start(ui: Any, view: Any) -> None:
    # Never call changes() again: it runs native UI processing. Do not use
    # the opponent's proxy, action history or unfiltered game unit objects.
    try:
        if (
            ui._game is not view._game
            or ui.view_faction != view.view_faction
            or view.phasing_faction != view.view_faction
        ):
            return
        changes = ui.last_action_changes
        if getattr(changes, "ar_type", None) != "start_turn":
            return
        key = _supply_key(view)
        if key in _SUPPLY_START:
            return
        events = changes.events or {}
        attrition = set(events.get("shredded_unit") or ())
        facts: dict[int, dict[str, Any]] = {}
        for pair in getattr(changes.units, "updated", ()) or ():
            new = pair.new
            if new.faction != view.view_faction or new.supply not in (0, 1):
                continue
            old = pair.orig
            if old.id != new.id or old.faction != new.faction:
                continue
            active, total = _strength_counts(old)
            now_active, now_total = _strength_counts(new)
            if new.id in attrition and total > now_total:
                facts[int(new.id)] = {"lost_to_supply": total - now_total}
                if active == 0:
                    facts[int(new.id)]["newly_suppressed_by_supply"] = 0
            elif old.supply == new.supply + 1 and total == now_total and active >= now_active:
                facts[int(new.id)] = {"newly_suppressed_by_supply": active - now_active}
        for old in getattr(changes.units, "removed", ()) or ():
            if old.faction == view.view_faction and old.id in attrition:
                facts[int(old.id)] = {
                    "removed": True, "name_key": old.name_brief,
                    "lost_to_supply": _strength_counts(old)[1],
                }
        # The UI may omit a removed counter on an intel marker. Only associate
        # an attrition ID with a KIA message if our own previous snapshot
        # also identifies it and it did not survive the start-turn update.
        if events.get("kia_by_supply"):
            previous = _TURN_BASELINES.get(_baseline_key(view), {})
            if previous.get("turn") == view.turn - 1 and previous.get("phase_index") == view.phase:
                for uid in attrition - facts.keys():
                    old_item = previous["units"].get(str(uid))
                    if (
                        old_item and old_item["faction"] == view.view_faction
                        and old_item.get("supply_level") == 0 and view.get_unit(uid) is None
                    ):
                        facts[int(uid)] = {"removed": True, "name": old_item["name"]}
        # Both are one-shot UI events. Keep them even if emergency supply
        # or movement changes the unit's live state later in this turn.
        used = set(events.get("supply_dump_taken") or ())
        failed = set(events.get("not_supplied_disruption") or ())
        affected = used | failed
        if affected:
            for unit in view.get_visible_units():
                if unit.faction != view.view_faction or unit.id not in affected:
                    continue
                fact = facts.setdefault(int(unit.id), {})
                fact["reserve_consumed"] = unit.id in used
                fact["supply_check_failed"] = unit.id in failed
        _SUPPLY_START[key] = facts
        while len(_SUPPLY_START) > _TURN_BASELINE_LIMIT:
            _SUPPLY_START.popitem(last=False)
    except (AttributeError, TypeError, ValueError):
        # A loaded game or a different UI version may lack a usable receipt.
        return


def _supply_warning(view: Any, unit: Any) -> dict[str, Any] | None:
    level = getattr(unit, "supply", None)
    if unit.faction != view.view_faction or level not in (0, 1, 2, 3):
        # Emergency/air supply can leave in_supply_standard false at level 3.
        return None
    facts = {}
    if getattr(view, "_game", None) is not None:
        facts = _SUPPLY_START.get(_supply_key(view), {}).get(int(unit.id), {})
    warning: dict[str, Any] = {"supply_level": int(level), "min_turns_out_of_supply": 3 - int(level)}
    notice = ""
    if facts.get("reserve_consumed"):
        warning["reserve_consumed"] = True
        notice += "Supply reserve consumed at turn start. "
    if facts.get("supply_check_failed"):
        warning["supply_check_failed"] = True
        notice += "Supply check failed due to disruption at turn start. "
    if level == 3:
        if not notice:
            return None
        warning["message"] = notice + "Currently supplied."
        if "newly_suppressed_by_supply" in facts:
            warning["newly_suppressed_by_supply"] = facts["newly_suppressed_by_supply"]
        return warning
    if level == 2:
        warning["message"] = notice + "First turn out of supply. No recovery. Another miss costs AP and suppresses strength."
        return warning
    lost = facts.get("lost_to_supply")
    newly = facts.get("newly_suppressed_by_supply")
    warning["newly_suppressed_by_supply"] = newly
    if lost is not None:
        warning.update(min_turns_out_of_supply=4, lost_to_supply=lost)
        effect = f"Lost {lost} step(s) to supply attrition this turn (stragglers or KIA)."
    elif newly is not None:
        effect = f"Newly suppressed by supply this turn: {newly} step(s) (specialists count)."
    else:
        # Manual p.29. Current suppression mixes combat and supply. Even a
        # comparison to last end_turn would include the opponent's attacks.
        effect = "New supply suppression unknown."
        exp = getattr(unit, "exp", None)
        if level == 1 and exp in (0, 1, 2, 3):
            cap = (3, 2, 1, 1)[int(exp)]
            warning["suppression_limit"] = cap
            effect += f" Experience limit {cap} step(s), including specialists."
    if level == 1:
        message = "Second turn out of supply. No AP. " + effect + " Next miss suppresses all strength."
    else:
        message = (
            "3+ turns out of supply. All strength suppressed, no AP, -1 MP, cannot capture territory. "
            + effect + " Each further miss costs up to 3 steps as stragglers or KIA. At zero the unit disappears."
        )
    warning["message"] = notice + message
    return warning


def _supply_losses(app: Any, view: Any, present: set[int]) -> dict[int, dict[str, Any]]:
    """Confirmed start-turn removals and explicitly qualified fallback hints."""
    losses = {}
    facts = _SUPPLY_START.get(_supply_key(view))
    for uid, fact in (facts or {}).items():
        if fact.get("removed") and uid not in present:
            losses[uid] = {
                "unit_id": uid, "name": fact.get("name") or _loc(app, fact.get("name_key")),
                "supply_loss": "confirmed", "lost_to_supply": fact.get("lost_to_supply"),
                "message": "Removed by prolonged supply failure. Remaining steps became stragglers or KIA.",
            }
    if facts is not None:
        return losses
    baseline = _TURN_BASELINES.get(_baseline_key(view))
    if baseline and int(view.turn) == baseline["turn"] + 1 and view.phase == baseline["phase_index"]:
        for old in baseline["units"].values():
            uid = old["id"]
            if old["faction"] == view.view_faction and old.get("supply_level") == 0 and uid not in present:
                losses[uid] = {
                    "unit_id": uid, "name": old["name"], "supply_loss": "possible",
                    "message": "Missing after 3+ turns out of supply. Another miss can remove up to 3 steps "
                               "as stragglers or KIA. Cause unconfirmed, combat is also possible.",
                }
    return losses


def _as_uv(value: Any) -> list[int] | None:
    try:
        return [int(value[0]), int(value[1])]
    except (TypeError, ValueError, IndexError):
        return None


def _unit_observation(app: Any, unit: Any) -> dict[str, Any]:
    """Small, seat-visible snapshot used only for before/after reporting."""
    return {
        "id": int(unit.id),
        "faction": str(getattr(unit, "faction", "") or ""),
        "name": _loc(app, getattr(unit, "name_brief", None)) or f"unit-{int(unit.id)}",
        "type": str(getattr(unit, "type", "") or ""),
        "type_name": _loc(app, getattr(unit, "type_brief", None)) or str(getattr(unit, "type", "") or ""),
        "uv": _as_uv(getattr(unit, "uv", None)),
        "steps": int(getattr(unit, "act_st", 0) or 0),
        "steps_max": int(getattr(unit, "max_st", 0) or 0),
        "steps_suppressed": int(getattr(unit, "sup_st", 0) or 0),
        "entrenchment": _jsonable(getattr(unit, "entr", None)),
        "in_supply": bool(getattr(unit, "in_supply_standard", False)),
        "in_hq_range": bool(getattr(unit, "in_hq_range", False)),
        "weak": bool(getattr(unit, "weak", False)),
    }


def _hq_observation(app: Any, hq: Any, *, own: bool) -> dict[str, Any]:
    result: dict[str, Any] = {
        "id": int(hq.id),
        "faction": str(getattr(hq, "faction", "") or ""),
        "name": _loc(app, getattr(hq, "name_brief", None)) or f"hq-{int(hq.id)}",
        "uv": _as_uv(getattr(hq, "uv", None)),
        # The native HQ sheet exposes supply for both sides.  This is public
        # logistics information, not the hidden force pool or command points.
        "supply": _jsonable(getattr(hq, "supply", None)),
    }
    if own:
        result["command_points"] = _jsonable(getattr(hq, "cp", None))
        result["command_points_max"] = _jsonable(getattr(hq, "max_cp", None))
    return result


def _objective_controller(view: Any, objective: Any) -> str | None:
    """Use the same seat-visible hex owner as get_map, independently of scoring.

    Objective.faction is scenario metadata. A captured objective may change
    hands again, and a non-spatial objective has no single controlling hex.
    """
    uv = _as_uv(getattr(objective, "uv", None))
    if uv is None or min(uv) < 0:
        return None
    try:
        return _owner_faction(view, view.get_uv_owner(tuple(uv)))
    except Exception:
        # Never substitute scenario allegiance for unavailable ownership.
        return None


def _objective_observation(app: Any, view: Any, objective: Any) -> dict[str, Any]:
    return {
        "id": int(objective.id),
        "name": _loc(app, getattr(objective, "name_brief", None)) or f"objective-{int(objective.id)}",
        "uv": _as_uv(getattr(objective, "uv", None)),
        "controlled_by": _objective_controller(view, objective),
        "captured": bool(getattr(objective, "captured", False)),
        "failed": bool(getattr(objective, "failed", False)),
        "earned": _jsonable(getattr(objective, "earned", None)),
        "points_now": _jsonable(getattr(objective, "_points_now", None)),
    }


def _observe_battlefield_state(app: Any, view: Any) -> dict[str, Any]:
    """Capture only units/HQs/objectives visible to the fixed seat right now."""
    own_faction = str(view.view_faction)
    units: dict[str, dict[str, Any]] = {}
    for unit in view.get_visible_units() or []:
        if bool(getattr(unit, "kia", False)):
            continue
        item = _unit_observation(app, unit)
        if item["faction"] == own_faction:
            item["supply_level"] = _jsonable(getattr(unit, "supply", None))
            item["strength"] = _strength_breakdown(unit)
        units[str(item["id"])] = item
    hqs: dict[str, dict[str, Any]] = {}
    try:
        raw_hqs = list(view.get_visible_hqs() or [])
    except Exception:
        raw_hqs = []
    for hq in raw_hqs:
        item = _hq_observation(app, hq, own=str(hq.faction) == own_faction)
        hqs[str(item["id"])] = item
    objectives: dict[str, dict[str, Any]] = {}
    try:
        raw_objectives = list(view.get_visible_objectives() or [])
    except Exception:
        raw_objectives = []
    for objective in raw_objectives:
        item = _objective_observation(app, view, objective)
        objectives[str(item["id"])] = item
    return {
        "turn": int(view.turn),
        "phase_index": int(view.phase),
        "revision": _revision(view),
        "units": units,
        "hub_supply": _hub_supply(view),
        "hqs": hqs,
        "objectives": objectives,
    }


def _baseline_key(view: Any) -> tuple[int, str]:
    game = getattr(view, "_game", None)
    return (
        id(game) if game is not None else id(view),
        str(getattr(view, "view_faction", "") or ""),
    )


def _remember_turn_baseline(app: Any, view: Any) -> dict[str, Any]:
    """Remember what this seat could see immediately before ending its turn."""
    key = _baseline_key(view)
    snapshot = _observe_battlefield_state(app, view)
    if key not in _TURN_BASELINES and len(_TURN_BASELINES) >= _TURN_BASELINE_LIMIT:
        _TURN_BASELINES.pop(next(iter(_TURN_BASELINES)))
    _TURN_BASELINES[key] = snapshot
    return snapshot


_UNIT_CHANGE_FIELDS = (
    "steps",
    "steps_max",
    "steps_suppressed",
    "entrenchment",
    "in_supply",
    "supply_level",
    "in_hq_range",
    "weak",
)
_OBJECTIVE_CHANGE_FIELDS = (
    "controlled_by",
    "captured",
    "failed",
    "earned",
    "points_now",
)


def _field_changes(
    before: dict[str, Any], after: dict[str, Any], fields: tuple[str, ...]
) -> dict[str, dict[str, Any]]:
    changes: dict[str, dict[str, Any]] = {}
    for field in fields:
        if field not in before and field not in after:
            continue
        if before.get(field) != after.get(field):
            changes[field] = {"from": before.get(field), "to": after.get(field)}
    return changes


def _turn_start_report(
    app: Any, view: Any, *, baseline: dict[str, Any] | None = None
) -> dict[str, Any]:
    """Describe only differences between two seat-visible snapshots.

    This is deliberately an observation report, not a claim about the hidden
    opponent action list.  It cannot see routes through fog, hidden units or
    unspotted attacks.  Enemies that disappear are reported as "no longer
    spotted", never as destroyed or moved to a guessed location.
    """
    if baseline is None:
        baseline = _TURN_BASELINES.get(_baseline_key(view))
    if baseline is None:
        return {
            "available": False,
            "window": "since_your_last_end_turn",
            "reason": (
                "No seat-visible baseline is stored for this game yet. It is captured "
                "when the agent calls uoc2_end_turn; a bridge/game restart also clears it."
            ),
        }
    current = _observe_battlefield_state(app, view)
    own_faction = str(view.view_faction)
    changes: list[dict[str, Any]] = []
    counts: dict[str, int] = {
        "visible_enemy_moved": 0,
        "visible_enemy_changed": 0,
        "enemy_newly_spotted": 0,
        "enemy_no_longer_spotted": 0,
        "friendly_unit_moved": 0,
        "friendly_unit_changed": 0,
        "friendly_unit_appeared": 0,
        "friendly_unit_missing_from_view": 0,
        "hqs_changed": 0,
        "objectives_changed": 0,
    }
    old_units, new_units = baseline["units"], current["units"]
    supply_losses = _supply_losses(app, view, {int(uid) for uid in new_units})
    for unit_id, old in old_units.items():
        new = new_units.get(unit_id)
        friendly = str(old.get("faction", "")) == own_faction
        if new is None:
            if friendly:
                kind = "friendly_unit_missing_from_view"
            else:
                kind = "enemy_no_longer_spotted"
            changes.append(
                {
                    "kind": kind,
                    "unit_id": int(old["id"]),
                    "name": old.get("name"),
                    "type_name": old.get("type_name"),
                    "last_known": old,
                    **(supply_losses.get(int(old["id"]), {}) if friendly else {}),
                }
            )
            counts[kind] += 1
            continue
        moved = old.get("uv") != new.get("uv")
        field_changes = _field_changes(old, new, _UNIT_CHANGE_FIELDS)
        if friendly and old.get("strength") != new.get("strength"):
            field_changes.update(_field_changes(old, new, ("strength",)))
        if friendly:
            if moved:
                kind = "friendly_unit_moved"
            elif field_changes:
                kind = "friendly_unit_changed"
            else:
                continue
        else:
            if moved:
                kind = "visible_enemy_moved"
            elif field_changes:
                kind = "visible_enemy_changed"
            else:
                continue
        change: dict[str, Any] = {
            "kind": kind,
            "unit_id": int(new["id"]),
            "name": new.get("name"),
            "type_name": new.get("type_name"),
            "field_changes": field_changes,
        }
        if moved:
            change["from"] = old.get("uv")
            change["to"] = new.get("uv")
        else:
            change["at"] = new.get("uv")
        changes.append(change)
        counts[kind] += 1
    for unit_id, new in new_units.items():
        if unit_id in old_units:
            continue
        friendly = str(new.get("faction", "")) == own_faction
        kind = "friendly_unit_appeared" if friendly else "enemy_newly_spotted"
        changes.append(
            {
                "kind": kind,
                "unit_id": int(new["id"]),
                "name": new.get("name"),
                "type_name": new.get("type_name"),
                "current": new,
            }
        )
        counts[kind] += 1
    old_hqs, new_hqs = baseline.get("hqs", {}), current.get("hqs", {})
    hq_fields = ("uv", "command_points", "command_points_max", "supply")
    for hq_id in sorted(set(old_hqs) | set(new_hqs), key=int):
        old, new = old_hqs.get(hq_id), new_hqs.get(hq_id)
        if old is None:
            changes.append({"kind": "hq_newly_visible", "current": new})
            counts["hqs_changed"] += 1
        elif new is None:
            changes.append(
                {"kind": "hq_no_longer_visible", "last_known": old}
            )
            counts["hqs_changed"] += 1
        else:
            changed = _field_changes(old, new, hq_fields)
            if changed:
                changes.append(
                    {
                        "kind": "hq_changed",
                        "hq_id": int(new["id"]),
                        "name": new.get("name"),
                        "field_changes": changed,
                    }
                )
                counts["hqs_changed"] += 1
    old_objectives, new_objectives = baseline.get("objectives", {}), current.get("objectives", {})
    for objective_id in sorted(set(old_objectives) | set(new_objectives), key=int):
        old, new = old_objectives.get(objective_id), new_objectives.get(objective_id)
        if old is None:
            changes.append({"kind": "objective_newly_visible", "current": new})
            counts["objectives_changed"] += 1
        elif new is None:
            changes.append(
                {"kind": "objective_no_longer_visible", "last_known": old}
            )
            counts["objectives_changed"] += 1
        else:
            changed = _field_changes(old, new, _OBJECTIVE_CHANGE_FIELDS)
            if changed:
                changes.append(
                    {
                        "kind": "objective_changed",
                        "objective_id": int(new["id"]),
                        "name": new.get("name"),
                        "field_changes": changed,
                    }
                )
                counts["objectives_changed"] += 1
    parts: list[str] = []
    if counts["visible_enemy_moved"]:
        parts.append(f"{counts['visible_enemy_moved']} visible enemy unit(s) moved")
    if counts["visible_enemy_changed"]:
        parts.append(f"{counts['visible_enemy_changed']} visible enemy unit(s) changed state")
    if counts["enemy_newly_spotted"]:
        parts.append(f"{counts['enemy_newly_spotted']} enemy unit(s) newly spotted")
    if counts["enemy_no_longer_spotted"]:
        parts.append(f"{counts['enemy_no_longer_spotted']} previously seen enemy unit(s) no longer spotted")
    friendly_parts: list[str] = []
    if counts["friendly_unit_moved"]:
        friendly_parts.append(f"{counts['friendly_unit_moved']} moved")
    if counts["friendly_unit_changed"]:
        friendly_parts.append(f"{counts['friendly_unit_changed']} changed state")
    if counts["friendly_unit_appeared"]:
        friendly_parts.append(f"{counts['friendly_unit_appeared']} newly appeared")
    if counts["friendly_unit_missing_from_view"]:
        friendly_parts.append(f"{counts['friendly_unit_missing_from_view']} missing from the view")
        for uid, loss in supply_losses.items():
            friendly_parts.append(f"#{uid} supply attrition {loss['supply_loss']}")
    if friendly_parts:
        parts.append("friendly units: " + ", ".join(friendly_parts))
    if counts["hqs_changed"]:
        parts.append(f"{counts['hqs_changed']} HQ observation(s) changed")
    if counts["objectives_changed"]:
        parts.append(f"{counts['objectives_changed']} objective observation(s) changed")
    if parts:
        summary = (
            f"Visible changes since the end of your turn {baseline['turn']} "
            f"(revision {baseline['revision']}): " + "; ".join(parts) + "."
        )
    else:
        summary = (
            f"No changes among seat-visible units, HQs or objectives were detected "
            f"since the end of your turn {baseline['turn']} (revision {baseline['revision']}). "
            "Hidden activity may still have happened and is not inferable here."
        )
    return {
        "available": True,
        "window": "since_your_last_end_turn",
        "baseline": {
            "turn": baseline["turn"],
            "phase_index": baseline["phase_index"],
            "revision": baseline["revision"],
        },
        "current": {
            "turn": current["turn"],
            "phase_index": current["phase_index"],
            "revision": current["revision"],
        },
        "summary": summary,
        "changes": changes,
        "counts": counts,
        "caveats": [
            "Derived only from what this fixed seat could see at the two snapshots; no opponent routes or hidden units are used.",
            "An enemy unit listed as no longer spotted may have moved out of sight, been destroyed, or otherwise left observation; its current state is unknown.",
            "Friendly state changes can come from combat, forced movement, or automatic turn-start recovery/resupply; this is an observation report, not a causal action log.",
            "Enemy movement is the direct change between two visible positions, not the hidden route between them.",
        ],
    }


def _safe_turn_start_report(app: Any, view: Any) -> dict[str, Any]:
    try:
        return _turn_start_report(app, view)
    except Exception as exc:
        return {
            "available": False,
            "window": "since_your_last_end_turn",
            "reason": f"Could not build the visible-change report: {type(exc).__name__}: {exc}",
        }


def _combat_summary(app: Any, odds: Any, view: Any = None) -> dict[str, Any]:
    fields = (
        "att_total",
        "dfe_total",
        "raw_odds",
        "odds",
        "att_loss_odds",
        "dfe_loss_odds",
        "att_killed",
        "att_suppressed",
        "dfe_killed",
        "dfe_suppressed",
        "retreat_prob",
        "overrun_prob",
        "destr_prob",
        "att_stragglers",
        "dfe_stragglers",
        "att_xp",
        "dfe_xp",
    )
    result = {field: _jsonable(getattr(odds, field, None)) for field in fields}
    result["attacker"] = {"id": getattr(getattr(odds, "att", None), "id", None)}
    result["defender"] = {"id": getattr(getattr(odds, "dfe", None), "id", None)}
    # GameProxy.combat_odds() already asks the rules engine for the detailed
    # breakdown (with_info=True).  The old adapter kept only the totals.  Keep
    # the native breakdown too: the combat sheet's explanatory rows and every
    # shift table are what let a human player understand the forecast.
    details: dict[str, Any] = {}
    for key, value in vars(odds).items():
        # These hold live game/unit objects, not scalar breakdown data. Do not
        # recursively serialise them: the Game object reaches most of the
        # process and would turn a combat preview into a multi-megabyte reply.
        if key in {"att", "dfe", "game", "att_view"} or str(key).startswith("_"):
            continue
        details[str(key)] = _jsonable(value)
    ship = getattr(odds, "naval_defensive_fire", None)
    if ship:
        result["naval_defense"] = _battle_support(view, ship, getattr(odds, "combat_shifts", None))
    result["native_details"] = details
    result["information"] = _combat_info_rows(app, getattr(odds, "information", None))
    result["conditions"] = _combat_info_rows(app, getattr(odds, "conditions", None))
    return result


def _combat_info_rows(app: Any, items: Any) -> list[dict[str, Any]]:
    """Normalise the combat sheet's ``_CombatInfo(name_id, params)`` rows."""
    rows: list[dict[str, Any]] = []
    for item in list(items or []):
        name_id = getattr(item, "name_id", None)
        params = getattr(item, "params", None)
        if name_id is None and isinstance(item, (list, tuple)) and len(item) == 2:
            name_id, params = item
        if name_id is None:
            rows.append({"raw": _jsonable(item)})
            continue
        text = _loc(app, name_id)
        row: dict[str, Any] = {
            "name_id": str(name_id),
            "params": _jsonable(params),
        }
        if text and text != str(name_id):
            row["text"] = text
        rows.append(row)
    return rows


def _chance_percent(value: Any) -> float | int | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number):
        return None
    percent = round(number * 100, 1)
    return int(percent) if percent == int(percent) else percent


_FORECAST_NOTE = (
    "Projected native game values, not a guaranteed result. Actual combat "
    "losses, suppression, retreat, overrun and stragglers are randomized; "
    "retreat/overrun/destruction chances are explicit probabilities."
)


def _combat_forecast(summary: dict[str, Any]) -> dict[str, Any]:
    """Translate the game's combat table values into player-facing clues."""
    own_losses = int(summary.get("att_killed") or 0)
    own_suppressed = int(summary.get("att_suppressed") or 0)
    enemy_losses = int(summary.get("dfe_killed") or 0)
    enemy_suppressed = int(summary.get("dfe_suppressed") or 0)
    retreat = _chance_percent(summary.get("retreat_prob"))
    overrun = _chance_percent(summary.get("overrun_prob"))
    destruction = _chance_percent(summary.get("destr_prob"))
    parts = []
    if enemy_losses or enemy_suppressed:
        parts.append(
            f"defender projected to lose {enemy_losses} steps and have {enemy_suppressed} suppressed"
        )
    if own_losses or own_suppressed:
        parts.append(
            f"your unit projected to lose {own_losses} steps and have {own_suppressed} suppressed"
        )
    if retreat:
        parts.append(f"{retreat}% chance the defender retreats")
    if overrun:
        parts.append(f"{overrun}% chance of overrun")
    if destruction:
        parts.append(f"{destruction}% chance the defender is destroyed")
    own_str = int(summary.get("att_stragglers") or 0)
    enemy_str = int(summary.get("dfe_stragglers") or 0)
    if own_str:
        parts.append(f"your side may leave {own_str} stragglers")
    if enemy_str:
        parts.append(f"the enemy may leave {enemy_str} stragglers")
    if not parts:
        parts.append("no immediate loss is projected")
    return {
        "attacker_strength": summary.get("att_total"),
        "defender_strength": summary.get("dfe_total"),
        **({"naval_defense": summary["naval_defense"]} if summary.get("naval_defense") else {}),
        "own_step_losses": own_losses,
        "own_suppressed_steps": own_suppressed,
        "enemy_step_losses": enemy_losses,
        "enemy_suppressed_steps": enemy_suppressed,
        "retreat_chance_percent": retreat,
        "overrun_chance_percent": overrun,
        "destruction_chance_percent": destruction,
        "own_stragglers": own_str,
        "enemy_stragglers": enemy_str,
        "guaranteed": False,
        "forecast_note": _FORECAST_NOTE,
        "summary": (
            "Game forecast (projected, not guaranteed): "
            + "; ".join(parts)
            + ". Actual losses and suppression can differ."
        ),
    }


def _forecast_short(summary: dict[str, Any]) -> str:
    """One-line forecast for the digest; details stay in unit guidance/preview."""
    parts = []
    if int(summary.get("dfe_killed") or 0):
        parts.append(f"enemy −{int(summary['dfe_killed'])} steps")
    if int(summary.get("dfe_suppressed") or 0):
        parts.append(f"enemy {int(summary['dfe_suppressed'])} suppressed")
    if int(summary.get("att_killed") or 0):
        parts.append(f"own −{int(summary['att_killed'])} steps")
    if int(summary.get("att_suppressed") or 0):
        parts.append(f"own {int(summary['att_suppressed'])} suppressed")
    retreat = _chance_percent(summary.get("retreat_prob"))
    overrun = _chance_percent(summary.get("overrun_prob"))
    if retreat:
        parts.append(f"retreat {retreat}%")
    if overrun:
        parts.append(f"overrun {overrun}%")
    if int(summary.get("dfe_stragglers") or 0):
        parts.append(f"enemy stragglers {int(summary['dfe_stragglers'])}")
    if int(summary.get("att_stragglers") or 0):
        parts.append(f"own stragglers {int(summary['att_stragglers'])}")
    return ("projected: " + ", ".join(parts)) if parts else "projected: no immediate loss"


def _unit_summary(app: Any, view: Any, unit: Any, *, detail: bool = False) -> dict[str, Any]:
    try:
        actionable = bool(view.is_unit_actionable(unit.id, True))
    except Exception:
        actionable = False
    result: dict[str, Any] = {
        "id": int(unit.id),
        "faction": str(unit.faction),
        "name": _loc(app, unit.name_brief),
        "type": str(unit.type),
        "type_name": _loc(app, unit.type_brief),
        "uv": _jsonable(unit.uv),
        "hq_id": _jsonable(unit.hq_id),
        "steps": int(unit.act_st),
        "steps_max": int(unit.max_st),
        "steps_suppressed": int(unit.sup_st),
        "attack": _jsonable(unit.attack),
        "defense": _jsonable(unit.defense),
        "armor": _jsonable(unit.armor),
        "armor_defense": bool(unit.armor_def),
        "movement_type": str(unit.movement),
        "movement_remaining": _jsonable(unit.mp),
        "movement_max": _jsonable(unit.move),
        "extended_movement": _jsonable(getattr(unit, "xmove", None)),
        "action_points": _jsonable(getattr(unit, "ap", None)),
        "action_points_state": _ap_state_label(getattr(unit, "ap", None)),
        # Native view units already crop hidden defense flags.  Read only this
        # seat-visible field; never fall back to raw Game/unit.hidden_defense.
        "hq_defense": _jsonable(getattr(unit, "hq_defense", None)),
        "experience_level": _jsonable(unit.exp),
        "xp": _jsonable(unit.xp),
        "entrenchment": _jsonable(unit.entr),
        "in_supply": bool(unit.in_supply_standard),
        "in_hq_range": bool(unit.in_hq_range),
        "over_supply": bool(unit.oversupply),
        "supply_dump": bool(unit.supply_dump),
        "phasing": bool(unit.phasing),
        "actionable": actionable,
    }
    warning = _supply_warning(view, unit)
    if warning:
        result["supply_warning"] = warning
    if unit.faction == view.view_faction:
        result["strength"] = _strength_breakdown(unit)
        if not unit.in_hq_range:
            result["command_warning"] = "Outside HQ range. Check available HQ actions before relying on support."
    if detail:
        protection = _cover(view, unit.uv, unit.faction)
        if protection:
            result["naval_defense"] = protection

        def optional(name: str, default: Any = None) -> Any:
            try:
                return getattr(unit, name, default)
            except Exception:
                return default

        recon_in_force = None
        try:
            recon_in_force = bool(unit.can_make_recon_in_force())
        except Exception:
            pass
        result.update(
            {
                "losses": int(unit.losses),
                "losses_note": "Native losses can include suppression. Use combat_losses on action receipts for KIA.",
                "retreated": int(unit.retreated),
                "supply_level": _jsonable(unit.supply),
                "supplied_by": _jsonable(unit.supplied_by),
                "supply_dump": bool(unit.supply_dump),
                "nationality": str(optional("nationality", "") or ""),
                "description_type": str(optional("desc_unit_type", "") or ""),
                "weak": bool(optional("weak", False)),
                "action_points": _jsonable(optional("ap")),
                "action_points_at_start": optional("ap_start_turn"),
                "max_specialists": _jsonable(optional("max_spec")),
                "equipment": _jsonable(optional("equipment")),
                "equipment_quality": _jsonable(optional("equipment_q")),
                "loss_queue": _jsonable(optional("loss_queue")),
                "original_movement_type": str(optional("orig_movement", "") or ""),
                "extended_movement": _jsonable(optional("xmove")),
                "extended_movement_with_motor_pool": _jsonable(
                    optional("xmove_motor_pool")
                ),
                "motor_pool": _jsonable(optional("motor_pool")),
                "aerial_transport_asset_type": _jsonable(optional("ppa_type")),
                "recon_in_force_available": recon_in_force,
                "specialists": [
                    {
                        "type": str(spec.type),
                        "name": _loc(app, spec.name_brief),
                        "full_name": _loc(app, getattr(spec, "name_full", None)),
                        "nationality": str(getattr(spec, "nationality", "") or ""),
                        "index": _jsonable(getattr(spec, "idx", None)),
                        "active": bool(spec.active),
                        "attack": _jsonable(spec.attack),
                        "defense": _jsonable(spec.defense),
                        "armor": _jsonable(spec.armor),
                        "artillery": _jsonable(spec.artillery),
                        "flags": list(spec.flags or ()),
                        "captured": bool(spec.captured),
                    }
                    for spec in (unit.specs or [])
                ],
            }
        )
    return result


def _unit_brief(app: Any, view: Any, unit: Any) -> dict[str, Any]:
    summary = _unit_summary(app, view, unit)
    keys = (
        "id",
        "faction",
        "name",
        "type_name",
        "uv",
        "steps",
        "steps_max",
        "steps_suppressed",
        "attack",
        "defense",
        "armor",
        "movement_remaining",
        "entrenchment",
        "in_supply",
        "supply_warning",
        "strength",
        "command_warning",
        "in_hq_range",
        "actionable",
    )
    return {key: summary[key] for key in keys if key in summary}


def _combat_forecast_brief(forecast: dict[str, Any]) -> dict[str, Any]:
    return {
        key: forecast[key]
        for key in (
            "own_step_losses",
            "own_suppressed_steps",
            "enemy_step_losses",
            "enemy_suppressed_steps",
            "retreat_chance_percent",
            "overrun_chance_percent",
            "guaranteed",
            "forecast_note",
            "summary",
            "naval_defense",
        ) if key in forecast
    }


def _friendly_units(app: Any, view: Any) -> list[Any]:
    return [
        unit
        for unit in view.get_visible_units()
        if unit.faction == view.view_faction and not getattr(unit, "kia", False)
    ]


def _visible_enemies(view: Any) -> list[Any]:
    return [
        unit
        for unit in view.get_visible_units()
        if unit.faction != view.view_faction and not getattr(unit, "kia", False)
    ]


def _direct_hqs(view: Any) -> list[Any]:
    return [
        hq
        for hq in view.get_visible_hqs()
        if hq.faction == view.view_faction
    ]


_HQ_ACTION_FLAG_VARIANTS = (
    ("super_transfer", "transfer"),
    ("kampfgruppe", "security_unit"),
    ("oversupply", "supply_dump"),
    ("set_piece_with_engineers", "set_piece_attack"),
)


def _hq_action_variants(hq: Any) -> list[str]:
    """Return native presentation aliases enabled on this HQ.

    These are not separate action classes in the game.  The native action
    (transfer/security_unit/supply_dump/set_piece_attack) checks the HQ flag
    and changes its range, straggler handling, movement cost or prerequisite.
    Surface the alias so callers can see when the ordinary action is the
    special human-UI variant.
    """
    result: list[str] = []
    for flag, base in _HQ_ACTION_FLAG_VARIANTS:
        try:
            if bool(hq.has_action_flag(base, flag)):
                result.append(flag)
        except Exception:
            continue
    return result


def _hq_action_variant(hq: Any, kind: str) -> str | None:
    aliases = {
        "transfer": "super_transfer",
        "security_unit": "kampfgruppe",
        "supply_dump": "oversupply",
        "set_piece_attack": "set_piece_with_engineers",
    }
    variant = aliases.get(str(kind))
    if not variant:
        return None
    return variant if variant in _hq_action_variants(hq) else None


def _previous_turn(view: Any) -> dict[str, Any]:
    previous = _TURN_BASELINES.get(_baseline_key(view))
    if previous and previous["turn"] + 1 == view.turn and previous["phase_index"] == view.phase:
        return previous
    return {}


def _hq_warning(view: Any, hq: Any) -> dict[str, Any] | None:
    if hq.faction != view.view_faction:
        return None
    old = _previous_turn(view).get("hqs", {}).get(str(hq.id), {})
    previous_max = old.get("command_points_max")
    supply = _jsonable(getattr(hq, "supply", None))
    reasons = []
    if supply in (0, 1, 2):
        reasons.append("out_of_supply")
    # max_cp is already the usable ceiling. max_cp_sup is a flag, not a
    # number to subtract. Spending CP does not lower the ceiling.
    if getattr(hq, "max_cp_sup", False):
        reasons.append("cp_limit_suppressed")
    if previous_max is not None and int(hq.max_cp) < previous_max:
        reasons.append("cp_limit_dropped")
    if getattr(hq, "overrun", False):
        reasons.append("overrun")
    branches = getattr(hq, "branch_levels", None) or {}
    suppressed = {
        str(branch): int(info.suppressed)
        for branch, info in branches.items() if (getattr(info, "suppressed", 0) or 0) > 0
    }
    if suppressed:
        reasons.append("branches_suppressed")
    if not reasons:
        return None
    return {
        "hq_id": int(hq.id), "reasons": reasons, "supply_level": supply,
        "command_points": int(hq.cp), "command_points_max": int(hq.max_cp),
        "previous_max": previous_max, "suppressed_branches": suppressed,
    }


def _hq_summary(app: Any, view: Any, hq: Any) -> dict[str, Any]:
    def optional(name: str, default: Any = None) -> Any:
        try:
            return getattr(hq, name, default)
        except Exception:
            return default

    try:
        next_prisoner_target = _jsonable(view.hq_prisoner_target(int(hq.id)))
    except Exception:
        next_prisoner_target = None
    return {
        "id": int(hq.id),
        "faction": str(hq.faction),
        "name": _loc(app, hq.name_brief),
        "full_name": _loc(app, optional("name_full")),
        "short_name": _loc(app, optional("name_super_brief")),
        "template": str(optional("template", "") or ""),
        "uv": _jsonable(hq.uv),
        "general": _loc(app, getattr(getattr(hq, "general_data", None), "name_brief", optional("general"))),
        "general_full_name": _loc(app, optional("general_full")),
        "nationality": str(optional("nationality", "") or ""),
        "command_points": int(hq.cp),
        "command_points_max": int(hq.max_cp),
        "command_points_max_suppressed": optional("max_cp_sup"),
        "command_warning": _hq_warning(view, hq),
        "xp": _jsonable(optional("xp")),
        "xp_target": _jsonable(optional("xp_target")),
        "supply": _jsonable(optional("supply")),
        "supply_range": _jsonable(
            optional("fixed_range")
            if optional("fixed_range") is not None
            else optional("mp_range")
        ),
        "fixed_range": _jsonable(optional("fixed_range")),
        "mp_range": _jsonable(optional("mp_range")),
        "mp_movement": _jsonable(optional("mp_movement")),
        "mp_rail": _jsonable(optional("mp_rail")),
        "fixed_movement": _jsonable(optional("fixed_movement")),
        "prisoners": _jsonable(optional("prisoners")),
        "next_intel_prisoner_target": next_prisoner_target,
        "loss_count": _jsonable(optional("loss_count")),
        "number_of_xs": _jsonable(optional("number_of_xs")),
        "force_pool_max_steps": _jsonable(optional("fp_max_steps")),
        "branch_levels": _jsonable(optional("branch_levels", {})),
        "action_flags": _hq_action_variants(hq),
        "motor_pool_flag": optional("motor_pool_flag"),
        "intelligence_revealed": _jsonable(optional("intels_revealed")),
        "trucks": _jsonable(optional("trucks")),
        "persistent": optional("persistent"),
        "overrun": optional("overrun"),
        "phasing": bool(optional("phasing", False)),
        "moved": bool(optional("moved", False)),
        "in_deployment_phase": bool(getattr(hq, "in_deployment_phase", False)),
    }


def _hq_brief(app: Any, view: Any, hq: Any) -> dict[str, Any]:
    return {
        "id": int(hq.id),
        "name": _loc(app, hq.name_brief),
        "uv": _jsonable(hq.uv),
        "command_points": int(hq.cp),
        "command_points_max": int(hq.max_cp),
        "general": _loc(app, getattr(getattr(hq, "general_data", None), "name_brief", hq.general)),
        "moved": bool(hq.moved),
    }


def _objective_summary(app: Any, objective: Any, *, controlled_by: str | None = None) -> dict[str, Any]:
    model = getattr(objective, "model", None)
    points = getattr(objective, "_points_now", None)
    return {
        "id": int(objective.id),
        "name": _loc(app, objective.name_brief),
        "full_name": _loc(app, getattr(objective, "name_full", None)),
        "description": _loc(app, getattr(objective, "description", None)),
        "primary": bool(objective.primary),
        "controlled_by": controlled_by,
        "for_faction": str(getattr(objective, "player_faction", "")),
        "uv": _jsonable(getattr(objective, "uv", None)),
        "type": str(getattr(model, "type", "")) if model is not None else None,
        "turns_required": _jsonable(getattr(objective, "turns", None)),
        "captured": bool(getattr(objective, "captured", False)),
        "failed": bool(getattr(objective, "failed", False)),
        "earned": _jsonable(getattr(objective, "earned", None)),
        "points_now": _jsonable(points),
        "total_score": _jsonable(getattr(objective, "_total_score", None)),
        "model": _jsonable(getattr(objective, "model", None)),
        "reward": _jsonable(getattr(objective, "reward", None)),
    }


def _objective_brief(app: Any, objective: Any) -> dict[str, Any]:
    result = {
        "id": int(objective.id),
        "name": _loc(app, objective.name_brief),
        "primary": bool(objective.primary),
        "uv": _jsonable(getattr(objective, "uv", None)),
        "type": str(getattr(getattr(objective, "model", None), "type", "") or ""),
        "turns_required": _jsonable(getattr(objective, "turns", None)),
        "captured": bool(getattr(objective, "captured", False)),
    }
    if bool(getattr(objective, "failed", False)):
        result["failed"] = True
    points = getattr(objective, "_points_now", None)
    if points is not None:
        result["points_now"] = _jsonable(points)
    return result


_FINAL_RESULT_FIELDS = (
    "standalone",
    "campaign_name",
    "player_faction",
    "win",
    "victory_level",
    "scenario_score",
    "scenario_prestige",
    "scenario_supply",
    "enemy_kia",
    "enemy_prisoners",
    "milestones",
    "losses_nationality",
    "losses_equipment",
)


def _final_result(view: Any) -> dict[str, Any]:
    """Expose the game's own debrief/scoreboard once the scenario is over.

    This mirrors GameWorldCtrl._show_end_game_dialog(), which reads
    GameProxy.debrief_info() and its final scenario score.  It is strictly a
    read: no native UI modal is opened and no game state is modified.
    """
    try:
        finished = bool(view.is_game_finished())
    except Exception:
        finished = False
    if not finished:
        return {
            "available": False,
            "reason": "The scenario is still in progress; the final debrief exists only after it ends.",
        }
    result: dict[str, Any] = {
        "available": True,
        "source": "GameProxy.debrief_info()",
    }
    try:
        info = view.debrief_info()
    except Exception as exc:
        result["available"] = False
        result["error"] = f"{type(exc).__name__}: {exc}"
        return result
    if info is None:
        result["available"] = False
        result["error"] = "The game returned no debrief information."
        return result
    for name in _FINAL_RESULT_FIELDS:
        try:
            result[name] = _jsonable(getattr(info, name))
        except Exception as exc:
            result.setdefault("field_errors", {})[name] = f"{type(exc).__name__}: {exc}"
    return result


def _hub_supply(view: Any) -> dict[int, dict[str, Any]] | None:
    """Current friendly hub connectivity. The native get_ct_* returns a count."""
    try:
        result = {}
        for hub in view.get_visible_supply_hubs() or ():
            if hub.faction != view.view_faction:
                continue
            supplied = getattr(hub, "in_supply_now", None)
            result[int(hub.id)] = {
                "uv": _as_uv(hub.uv),
                "supplied": bool(supplied) if supplied is not None else None,
            }
        return result
    except Exception:
        return None


def _logistics_alerts(view: Any) -> dict[str, Any]:
    hubs = _hub_supply(view)
    prior = _previous_turn(view).get("hub_supply") or {}
    disconnected = [
        {"hub_id": uid, "uv": hub["uv"], "newly_cut_off": prior.get(uid, {}).get("supplied")}
        for uid, hub in (hubs or {}).items() if hub["supplied"] is False
    ]
    count = None
    if hubs is not None and all(row["supplied"] is not None for row in hubs.values()):
        count = len(disconnected)
    elif getattr(view, "phasing_faction", None) == view.view_faction:
        try:
            count = int(view.get_ct_supply_hubs_out_of_supply())
        except Exception:
            pass
    facts = _SUPPLY_START.get(_supply_key(view))
    return {
        "out_of_supply_hub_count": count,
        "out_of_supply_hubs": disconnected,
        "turn_start_events_available": facts is not None,
        "reserve_consumed_unit_ids": sorted(uid for uid, f in (facts or {}).items() if f.get("reserve_consumed")),
        "supply_check_failed_unit_ids": sorted(uid for uid, f in (facts or {}).items() if f.get("supply_check_failed")),
    }


def _command_alerts(view: Any, units: list[Any], hqs: list[Any]) -> dict[str, Any]:
    previous = _previous_turn(view).get("units", {})
    outside = sorted(int(u.id) for u in units if not getattr(u, "in_hq_range", True))
    return {
        "outside_hq_range_unit_ids": outside,
        "newly_outside_hq_range_unit_ids": [
            uid for uid in outside if previous.get(str(uid), {}).get("in_hq_range") is True
        ],
        "impaired_hqs": [warning for hq in hqs if (warning := _hq_warning(view, hq))],
        "support_hint": "Check uoc2_get_hq_options for current legal actions before counting on HQ support.",
    }


def _end_turn_check(result: dict[str, Any], arrivals: dict[str, Any]) -> dict[str, Any]:
    """Advisory only. This snapshot neither ends the turn nor reserves actions."""
    logistics, command = result["logistics_alerts"], result["command_alerts"]
    issues = {}
    for group in ("units", "hqs"):
        ready = [r["id"] for r in arrivals[group] if r["deployable_now"]]
        blocked = [r["id"] for r in arrivals[group] if r.get("no_arrival_position")]
        if ready:
            issues[f"deployable_{group}"] = ready
        if blocked:
            issues[f"no_arrival_position_{group}"] = blocked
    urgent = {
        "next_miss_attrition_unit_ids": [a["unit_id"] for a in result["supply_alerts"] if a.get("supply_level") == 0],
        "next_miss_full_suppression_unit_ids": [a["unit_id"] for a in result["supply_alerts"] if a.get("supply_level") == 1],
        "cut_off_hub_count": logistics["out_of_supply_hub_count"],
        "cut_off_hub_ids": [h["hub_id"] for h in logistics["out_of_supply_hubs"]],
        "impaired_hq_ids": [h["hq_id"] for h in command["impaired_hqs"]],
        "outside_hq_range_unit_ids": command["outside_hq_range_unit_ids"],
    }
    issues.update({key: value for key, value in urgent.items() if value})
    return {
        "revision": result["revision"], "read_only": True, "issues": issues,
        "arrivals_checked": arrivals.get("checked", True),
        "hub_status_checked": logistics["out_of_supply_hub_count"] is not None,
        "notice": (
            "Review issues using uoc2_get_strategic_options for arrivals or air supply and uoc2_get_hq_options for HQ support. "
            "Pass this revision to uoc2_end_turn if finished, or check again after acting."
        ),
    }


def _add_turn_warnings(
    app: Any, view: Any, units: list[Any], hqs: list[Any], result: dict[str, Any],
    enroute: dict[str, Any] | None = None,
) -> None:
    _naval_notice(view, result)
    losses = _supply_losses(app, view, {int(unit.id) for unit in units})
    warnings = []
    for unit in units:
        warning = _supply_warning(view, unit)
        if warning:
            warnings.append({
                "unit_id": int(unit.id), "name": _loc(app, unit.name_brief), **warning,
            })
    warnings.sort(key=lambda item: (-item["min_turns_out_of_supply"], item["unit_id"]))
    result["supply_alerts"] = [*losses.values(), *warnings]
    logistics = result["logistics_alerts"] = _logistics_alerts(view)
    command = result["command_alerts"] = _command_alerts(view, units, hqs)
    if result.get("can_act"):
        arrivals = enroute if enroute is not None else _enroute_inventory(app, view)
        result["end_turn_check"] = _end_turn_check(result, arrivals)
        ready = result["end_turn_check"]["issues"].get("deployable_units")
        if ready and "headline" in result:
            result["headline"] += f" {len(ready)} reinforcement unit(s) ready to deploy."
    if "headline" in result:
        if logistics["out_of_supply_hub_count"]:
            result["headline"] += f" {logistics['out_of_supply_hub_count']} supply hub(s) cut off."
        if command["outside_hq_range_unit_ids"] or command["impaired_hqs"]:
            result["headline"] += (
                f" {len(command['outside_hq_range_unit_ids'])} outside HQ range,"
                f" {len(command['impaired_hqs'])} impaired HQ(s)."
            )
    if "headline" in result and result["supply_alerts"]:
        urgent = [str(item["unit_id"]) for item in warnings if item["supply_level"] == 0]
        if losses:
            result["headline"] += " Missing units: " + ", ".join(
                f"#{uid} supply attrition {loss['supply_loss']}" for uid, loss in losses.items()
            ) + "."
        if urgent:
            result["headline"] += f" Next supply failure risks stragglers or elimination for #{', #'.join(urgent)}."
        result["headline"] += " Read supply_alerts."
    result["since_last_turn"] = _safe_turn_start_report(app, view)


def turn_brief(app: Any, seat: str) -> dict[str, Any]:
    ctrl, view = _require_agent_turn(app, seat, allow_finished=True)
    status = get_status(app, seat)
    finished = bool(status.get("finished"))
    units = _friendly_units(app, view)
    hqs = _direct_hqs(view)
    actionable = []
    if not finished:
        for unit in units:
            try:
                if view.is_unit_actionable(unit.id, True):
                    actionable.append(int(unit.id))
            except Exception:
                pass
    out_of_supply = [
        int(unit.id)
        for unit in units
        if not getattr(unit, "in_supply_standard", True)
    ]
    scores: dict[str, Any] = {}
    try:
        for label in view.get_score_labels():
            scores[str(label)] = _jsonable(view.get_score(label))
    except Exception:
        pass
    total_score = None
    try:
        total_score = _jsonable(view.get_scenario_score())
    except Exception:
        numeric_scores = [
            value for value in scores.values()
            if isinstance(value, (int, float)) and not isinstance(value, bool)
        ]
        if numeric_scores:
            total_score = sum(numeric_scores)
    result = {
        **status,
        "revision": _revision(view),
        "scenario": str(view.get_scenario_tag()),
        "date": str(view.get_turn_date()),
        "difficulty": str(view.difficulty),
        "prestige": _jsonable(view.prestige),
        "scores": scores,
        "total_score": total_score,
        "units_on_map": len(units),
        "actionable_unit_ids": actionable,
        "out_of_supply_unit_ids": out_of_supply,
        "headquarters": [_hq_brief(app, view, hq) for hq in hqs],
        "objectives": [
            _objective_summary(app, objective, controlled_by=_objective_controller(view, objective))
            for objective in view.get_visible_objectives()
        ],
        "counts": {
            "actionable_units": len(actionable),
            "out_of_supply_units": len(out_of_supply),
            "visible_enemy_units": len(_visible_enemies(view)),
        },
    }
    _add_turn_warnings(app, view, units, hqs, result)
    if finished:
        result["final_result"] = _final_result(view)
    return result


def list_units(app: Any, seat: str, unit_filter: str = "all") -> dict[str, Any]:
    ctrl, view = _require_agent_turn(app, seat, allow_finished=True)
    finished = bool(get_status(app, seat).get("finished"))
    allowed_filters = {"all", "friendly", "enemy", "actionable"}
    if unit_filter not in allowed_filters:
        raise DomainError("invalid_argument", f"filter must be one of {sorted(allowed_filters)}")
    result = []
    for unit in view.get_visible_units():
        friendly = unit.faction == view.view_faction
        summary = _unit_summary(app, view, unit)
        if finished:
            summary["actionable"] = False
        if unit_filter == "friendly" and not friendly:
            continue
        if unit_filter == "enemy" and friendly:
            continue
        if unit_filter == "actionable" and not summary["actionable"]:
            continue
        result.append(summary)
    result.sort(key=lambda item: (item["faction"], item["uv"][1], item["uv"][0], item["id"]))
    return {"filters": unit_filter, "count": len(result), "units": result, "revision": _revision(view)}


def _require_visible_unit(app: Any, view: Any, unit_id: int) -> Any:
    unit = view.get_unit(int(unit_id))
    if unit is not None:
        return unit
    loss = _supply_losses(app, view, set()).get(int(unit_id))
    message = f"Unit {unit_id} is not visible to your seat."
    if loss:
        raise DomainError("unit_not_found", message + " " + loss["message"], {"supply_alert": loss})
    raise DomainError("unit_not_found", message)


def get_unit(app: Any, seat: str, unit_id: int) -> dict[str, Any]:
    ctrl, view = _require_agent_turn(app, seat, allow_finished=True)
    unit = _require_visible_unit(app, view, unit_id)
    summary = _unit_summary(app, view, unit, detail=True)
    if get_status(app, seat).get("finished"):
        summary["actionable"] = False
    return {
        "unit": summary,
        "revision": _revision(view),
    }


def _edge_uv(value: Any) -> tuple[int, int]:
    try:
        u, v = value
        return int(u), int(v)
    except Exception as exc:
        raise DomainError("invalid_argument", f"Expected a two-number uv, got {value!r}") from exc


def _move_routes(view: Any, unit_id: int, ext: bool) -> Any:
    """Read one native route mode; old light-weight test doubles may omit ext."""
    try:
        return view.move_route(unit_id, bool(ext))
    except TypeError:
        if ext:
            return view.move_route(unit_id)
        return None


def _move_ext(action: dict[str, Any]) -> bool:
    value = action.get("ext", True)
    if not isinstance(value, bool):
        raise DomainError(
            "invalid_argument",
            "move.ext must be a boolean: true selects native extended movement, false selects normal movement.",
        )
    return value


# Native ``unit.ap`` / route_to_data.ap are small state codes, not AP counts.
# Manual §3.2 defines exactly three usable states: available, locked, expended.
# Native ap_none=0 and ap_conv=1 both mean no AP remains (is_unit_actionable
# excludes both); ap_conv records that the AP was converted to movement.
_AP_STATE_LABELS = {
    0: "expended",
    1: "expended",
    2: "locked",
    3: "available",
}
_AP_NATIVE_STATE_LABELS = {
    0: "spent_or_unavailable",
    1: "conversion",
    2: "locked",
    3: "available",
}


def _ap_state_label(value: Any) -> str | None:
    """Return the manual-facing AP state, collapsing equivalent spent codes."""
    if value is None:
        return None
    try:
        code = int(value)
    except (TypeError, ValueError):
        return None
    return _AP_STATE_LABELS.get(code, f"native_ap_{code}")


def _ap_native_state_label(value: Any) -> str | None:
    """Keep the raw native-code distinction while comparing semantic states."""
    if value is None:
        return None
    try:
        code = int(value)
    except (TypeError, ValueError):
        return None
    return _AP_NATIVE_STATE_LABELS.get(code, f"native_ap_{code}")


def _unit_options(app: Any, view: Any, unit: Any, *, verbose: bool = False) -> dict[str, Any]:
    result: dict[str, Any] = {
        "unit": _unit_summary(app, view, unit, detail=False),
        "moves": [],
        "attacks": [],
        "other_unit_actions_supported": False,
    }
    if unit.faction != view.view_faction:
        result["reason"] = "Enemy unit. Options can only be requested for units of your own seat."
        return result
    try:
        actionable = bool(view.is_unit_actionable(unit.id, True))
    except Exception:
        actionable = False
    if not actionable:
        result["reason"] = "This unit has no movement points or actions remaining."
        return result
    origin = _edge_uv(unit.uv)
    merged_routes: dict[tuple[Any, ...], dict[str, Any]] = {}
    # The native arrow has two distinct modes.  Enumerate both (extended first
    # for backward compatibility with the old default) and merge only when the
    # destination has exactly the same native route in both modes.
    for ext in (True, False):
        routes = _move_routes(view, int(unit.id), ext)
        if routes is None:
            continue
        for destination in routes.get_keys():
            destination = _edge_uv(destination)
            if destination == origin:
                continue
            # move_route() is a terrain/movement-point router. The game's own
            # unit strips additionally require the destination to be free of
            # units; action_move rejects occupied endpoints.
            try:
                if view.has_unit_at_uv(destination):
                    continue
            except Exception:
                pass
            node = routes.get(destination)
            if node is None:
                continue
            route = routes.route_to(destination)
            if not route:
                continue
            canonical_route = tuple(
                (int(point[0]), int(point[1])) for point in _jsonable(route)
            )
            route_key = (destination, canonical_route)
            existing = merged_routes.get(route_key)
            if existing is not None:
                existing.setdefault("also_legal_with", []).append(
                    "normal" if not ext else "extended"
                )
                continue
            move = {
                "kind": "move",
                "unit_id": int(unit.id),
                "to": list(destination),
                "mp_after": _jsonable(node.mp),
                "ext": ext,
                "route_mode": "extended" if ext else "normal",
            }
            if verbose:
                move.update(
                    {
                        "distance": _jsonable(node.distance),
                        "route_length": _jsonable(node.route_length),
                        "traffic_length": _jsonable(node.traffic_length),
                    }
                )
            result["moves"].append(move)
            merged_routes[route_key] = move
    for enemy in _visible_enemies(view):
        try:
            possible = bool(view.combat_possible(unit.id, enemy.id))
        except Exception:
            possible = False
        if not possible:
            continue
        odds = view.combat_odds(unit.id, enemy.id)
        result["attacks"].append(
            {
                "kind": "combat",
                "unit_id": int(unit.id),
                "target_id": int(enemy.id),
                "target_name": _loc(app, enemy.name_brief),
                "target_type": str(enemy.type),
                "target_uv": _jsonable(enemy.uv),
                "odds": _combat_summary(app, odds, view),
            }
        )
    for option in result["moves"] + result["attacks"]:
        _issue_option_id(view, str(view.view_faction), option)
    result["move_count"] = len(result["moves"])
    result["attack_count"] = len(result["attacks"])
    return result


def get_unit_options(
    app: Any, seat: str, unit_id: int, *, verbose: bool = False
) -> dict[str, Any]:
    ctrl, view = _require_agent_turn(app, seat)
    unit = _require_visible_unit(app, view, unit_id)
    result = _unit_options(app, view, unit, verbose=verbose)
    result["revision"] = _revision(view)
    return result


def _distances_to_goal(view: Any, goal: tuple[int, int]) -> dict[tuple[int, int], int]:
    """Shortest hex-graph distance from every reachable tile to a goal tile."""
    if goal is None:
        return {}
    try:
        start = _edge_uv(goal)
    except DomainError:
        return {}
    distances: dict[tuple[int, int], int] = {start: 0}
    pending: deque[tuple[int, int]] = deque([start])
    try:
        while pending:
            current = pending.popleft()
            for neighbour in view.playable_neighbours(current) or []:
                if hasattr(neighbour, "uv"):
                    neighbour = neighbour.uv
                if (
                    isinstance(neighbour, (tuple, list))
                    and len(neighbour) >= 2
                    and isinstance(neighbour[0], (int, float))
                    and isinstance(neighbour[1], (int, float))
                ):
                    key = _edge_uv(neighbour[:2])
                else:
                    continue
                if key not in distances:
                    distances[key] = distances[current] + 1
                    pending.append(key)
    except Exception:
        # Non-critical heuristic: callers fall back to a plain coordinate gap.
        return distances if len(distances) > 1 else {}
    return distances


def unit_guidance(
    app: Any,
    seat: str,
    unit_id: int,
    *,
    goal_uv: Any = None,
    goal_objective_id: int | None = None,
    limit: int = 5,
) -> dict[str, Any]:
    """Return a short, ranked, semantics-first shortlist for one friendly unit."""
    ctrl, view = _require_agent_turn(app, seat)
    unit = _require_visible_unit(app, view, unit_id)
    if goal_uv is not None and goal_objective_id is not None:
        raise DomainError("invalid_argument", "Pass either goal_uv or goal_objective_id, not both.")
    limit = max(1, min(int(limit), 20))
    goal = None
    objective_ref = None
    if goal_objective_id is not None:
        for objective in view.get_visible_objectives():
            if int(objective.id) == int(goal_objective_id):
                goal = _edge_uv(objective.uv)
                objective_ref = {"id": int(objective.id), "name": _loc(app, objective.name_brief)}
                break
        if goal is None:
            raise DomainError(
                "objective_not_found",
                f"Objective {goal_objective_id} is not currently visible to your seat.",
            )
    elif goal_uv is not None:
        goal = _edge_uv(goal_uv)

    full = _unit_options(app, view, unit, verbose=True)
    base: dict[str, Any] = {
        "unit": _unit_brief(app, view, unit),
        "revision": _revision(view),
        "moves_total": len(full["moves"]),
        "attacks_total": len(full["attacks"]),
        "moves_shown": 0,
        "attacks_shown": 0,
        "moves": [],
        "attacks": [],
        "note": (
            "Ranked shortlist for attention, not an optimal plan. "
            "Use uoc2_get_unit_options for every destination; all returned actions are legal now."
        ),
    }
    if "reason" in full:
        base["reason"] = full["reason"]
        return base

    attacks = sorted(
        full["attacks"],
        key=lambda item: float((item.get("odds") or {}).get("raw_odds") or float("-inf")),
        reverse=True,
    )
    for option in attacks[:limit]:
        base["attacks"].append(
            {
                "action": {
                    "kind": "combat",
                    "unit_id": int(option["unit_id"]),
                    "target_id": int(option["target_id"]),
                    **(
                        {"option_id": option["option_id"]}
                        if option.get("option_id") is not None
                        else {}
                    ),
                },
                "target": {
                    "id": int(option["target_id"]),
                    "name": option.get("target_name"),
                    "type": option.get("target_type"),
                    "uv": option.get("target_uv"),
                },
                "game_forecast": _combat_forecast_brief(_combat_forecast(option["odds"])),
            }
        )
    base["attacks_shown"] = len(base["attacks"])

    moves = list(full["moves"])
    origin = _edge_uv(unit.uv)
    if goal is not None:
        distances = _distances_to_goal(view, goal)
        use_graph = bool(distances)
        origin_distance = distances.get(origin) if use_graph else None
        for move in moves:
            destination = _edge_uv(move["to"])
            if use_graph:
                goal_distance = distances.get(destination)
            else:
                goal_distance = abs(destination[0] - goal[0]) + abs(destination[1] - goal[1])
            move["_goal_distance"] = goal_distance
            move["_goal_origin_distance"] = origin_distance
        moves.sort(
            key=lambda item: (
                item["_goal_distance"] if item["_goal_distance"] is not None else 10**9,
                -int(item["mp_after"]),
                int(item.get("distance") or 0),
            )
        )
        base["goal"] = {
            "uv": list(goal),
            "objective": objective_ref,
            "distance_method": "map_graph" if use_graph else "coordinate_fallback",
        }
    else:
        moves.sort(
            key=lambda item: (
                int(item.get("distance") or 0),
                -int(item["mp_after"]),
                int(item.get("traffic_length") or 0),
            )
        )
    for move in moves[:limit]:
        action = {
            "kind": "move",
            "unit_id": int(move["unit_id"]),
            "to": list(move["to"]),
            "ext": bool(move.get("ext", True)),
            **(
                {"option_id": move["option_id"]}
                if move.get("option_id") is not None
                else {}
            ),
        }
        item: dict[str, Any] = {
            "action": action,
            "mp_after": int(move["mp_after"]),
            "distance": move.get("distance"),
            "ext": bool(move.get("ext", True)),
            "route_mode": move.get("route_mode", "extended" if move.get("ext", True) else "normal"),
        }
        if goal is not None:
            target_distance = move.get("_goal_distance")
            old_distance = move.get("_goal_origin_distance")
            item["goal_distance"] = target_distance
            if target_distance is not None and old_distance is not None:
                delta = old_distance - target_distance
                if delta > 0:
                    item["why"] = f"{delta} hex closer to the goal ({old_distance}→{target_distance})"
                elif delta == 0:
                    item["why"] = f"same hex distance to the goal ({target_distance})"
                else:
                    item["why"] = f"{abs(delta)} hex farther from the goal ({old_distance}→{target_distance})"
            else:
                item["why"] = "near the top of the goal-directed ranking"
        else:
            item["why"] = (
                f"{move.get('distance', 'short')} hex move; retains {move['mp_after']} movement points"
            )
        base["moves"].append(item)
    base["moves_shown"] = len(base["moves"])
    if goal is not None:
        base["trajectory"] = "towards_goal" if any(
            move.get("_goal_distance") is not None
            and move.get("_goal_origin_distance") is not None
            and move["_goal_distance"] < move["_goal_origin_distance"]
            for move in moves[:limit]
        ) else "no_closer_destination_in_top_shortlist"
    return base


def turn_digest(app: Any, seat: str) -> dict[str, Any]:
    """Condense the turn into a handful of decision-relevant, game-derived facts."""
    ctrl, view = _require_agent_turn(app, seat, allow_finished=True)
    status = get_status(app, seat)
    finished = bool(status.get("finished"))
    units = _friendly_units(app, view)
    enemies = _visible_enemies(view)
    hqs = _direct_hqs(view)
    actionable_ids: list[int] = []
    low_strength: list[dict[str, Any]] = []
    out_of_supply: list[int] = []
    for unit in units:
        if not finished:
            try:
                is_actionable = bool(view.is_unit_actionable(unit.id, True))
            except Exception:
                is_actionable = False
            if is_actionable:
                actionable_ids.append(int(unit.id))
        if int(unit.max_st) > 0 and int(unit.act_st) * 5 <= int(unit.max_st) * 2:
            low_strength.append(
                {
                    "id": int(unit.id),
                    "steps": int(unit.act_st),
                    "steps_max": int(unit.max_st),
                    "strength": _strength_breakdown(unit),
                }
            )
        if not bool(unit.in_supply_standard):
            out_of_supply.append(int(unit.id))
    low_strength.sort(key=lambda item: (item["steps"] / item["steps_max"], item["id"]))
    low_strength = low_strength[:3]

    attack_candidates: list[dict[str, Any]] = []
    if actionable_ids:
        for unit in units:
            if int(unit.id) not in actionable_ids:
                continue
            for enemy in enemies:
                try:
                    if not bool(view.combat_possible(unit.id, enemy.id)):
                        continue
                    odds = view.combat_odds(unit.id, enemy.id)
                except Exception:
                    continue
                summary = _combat_summary(app, odds, view)
                attack_candidates.append(
                    {
                        "unit_id": int(unit.id),
                        "target_id": int(enemy.id),
                        "target_name": _loc(app, enemy.name_brief),
                        "target_uv": _jsonable(enemy.uv),
                        "odds": summary,
                    }
                )
    attack_candidates.sort(key=lambda item: float(item["odds"].get("raw_odds") or float("-inf")), reverse=True)
    objectives = list(view.get_visible_objectives())
    primary_pending = [
        objective
        for objective in objectives
        if bool(objective.primary)
        and not bool(getattr(objective, "captured", False))
        and not bool(getattr(objective, "failed", False))
    ]
    primary_pending.sort(key=lambda objective: int(objective.id))
    bonus_pending = [
        objective
        for objective in objectives
        if not bool(objective.primary)
        and not bool(getattr(objective, "captured", False))
        and not bool(getattr(objective, "failed", False))
    ]
    if finished:
        headline = (
            f"The scenario has finished on {view.get_turn_date()} "
            f"(turn {int(view.turn)}/{int(view.num_turns)}); actions are disabled. "
            "The final board, history and debrief remain available read-only."
        )
    else:
        headline = (
            f"{view.view_faction.title()} turn {int(view.turn)}, {view.get_turn_date()}: "
            f"{len(actionable_ids)} can act, {len(enemies)} enemies visible, "
            f"{len(attack_candidates)} attack options, {len(out_of_supply)} without standard supply."
        )
    enroute = _enroute_inventory(app, view)
    waiting_hqs = enroute["hqs"]
    enemy_waiting_hqs = enroute["enemy_hqs"]
    enemy_waiting_units = enroute["enemy_units"]
    deployable_hqs = [entry for entry in waiting_hqs if entry.get("deployable_now")]
    if waiting_hqs:
        headline += f" {len(waiting_hqs)} friendly HQ(s) enroute, {len(deployable_hqs)} deployable now."
    if enemy_waiting_hqs or enemy_waiting_units:
        headline += (
            f" Enemy schedule visible: {len(enemy_waiting_hqs)} HQ(s), "
            f"{len(enemy_waiting_units)} unit(s)."
        )
    try:
        topbar = _topbar_info(view)
    except Exception:
        topbar = None
    result = {
        "in_game": True,
        "phase": status["phase"],
        "seat": seat,
        "turn": int(view.turn),
        "date": str(view.get_turn_date()),
        "scenario": str(view.get_scenario_tag()),
        "revision": _revision(view),
        "can_act": bool(status["can_act"]),
        "finished": finished,
        "headline": headline,
        "actionable_unit_ids": sorted(actionable_ids),
        "objectives_to_take": [
            {
                "id": int(objective.id),
                "name": _loc(app, objective.name_brief),
                "uv": _jsonable(objective.uv),
            }
            for objective in primary_pending
        ],
        "bonus_objectives_pending": len(bonus_pending),
        "hqs": [
            {
                "id": int(hq.id),
                "command_points": int(hq.cp),
                "max": int(hq.max_cp),
            }
            for hq in hqs
        ],
        "enroute_hqs": [
            {
                "id": entry["id"],
                "name": entry["name"],
                "delay": entry["delay"],
                "deployable_now": entry["deployable_now"],
                "positions": entry["positions"],
            }
            for entry in waiting_hqs
        ],
        "enroute_units": enroute["units"],
        "enemy_enroute_hqs": enemy_waiting_hqs,
        "enemy_enroute_units": enemy_waiting_units,
        "topbar": topbar,
        "attention": {
            "out_of_supply_unit_ids": out_of_supply,
            "low_strength": low_strength,
        },
        "attack_opportunities": [
            {
                "action": {"kind": "combat", "unit_id": item["unit_id"], "target_id": item["target_id"]},
                "target_name": item["target_name"],
                "target_uv": item["target_uv"],
                "forecast": _forecast_short(item["odds"]),
            }
            for item in attack_candidates[:3]
        ],
    }
    _add_turn_warnings(app, view, units, hqs, result, enroute)
    result["situation_hint"] = (
        "Call uoc2_get_situation for the integrated, seat-filtered terrain/control/forces "
        "map with roads/rail/rivers/bridges layers, transport edges and notable hexes "
        "instead of taking desktop screenshots."
    )
    if finished:
        result["final_result"] = _final_result(view)
        result["forecast_note"] = _FORECAST_NOTE
        try:
            result["scores"] = {
                str(label): _jsonable(view.get_score(label))
                for label in view.get_score_labels()
            }
            result["total_score"] = _jsonable(view.get_scenario_score())
        except Exception:
            pass
    else:
        result["forecast_note"] = _FORECAST_NOTE
    return result


def _position_tuples(raw_positions: Any) -> list[tuple[int, int]]:
    if raw_positions is None:
        return []
    try:
        values = list(raw_positions)
    except Exception:
        return []
    positions: set[tuple[int, int]] = set()
    for raw in values:
        try:
            positions.add(_edge_uv(raw))
        except DomainError:
            continue
        except Exception:
            continue
    return sorted(positions)


def _enroute_inventory(app: Any, view: Any) -> dict[str, Any]:
    """Enumerate scheduled arrivals for BOTH sides, visible to this seat.

    The native enroute list takes ``is_phasing``: True is the side whose turn
    it is, False is the opponent.  Human players get both lists from the
    gamebar ("enemy units/HQs scheduled by turn").  The old adapter only asked
    for True and additionally filtered to its own faction.  Query both sides,
    keep own entries deployable/actionable as before, and expose the opposing
    schedule as read-only information (never as deploy actions).
    """
    result: dict[str, Any] = {
        "hqs": [],
        "units": [],
        "enemy_hqs": [],
        "enemy_units": [],
    }

    def screen_position(uv: tuple[int, int], *, for_unit: bool) -> str | None:
        """Mirror the native enroute check_action preconditions that can be
        evaluated on the seat-filtered view, without revealing hidden units.
        """
        owner_fn = getattr(view, "get_uv_owner", None)
        if callable(owner_fn):
            try:
                if not _owner_matches_view(view, owner_fn(uv)):
                    return "not_owned_by_seat"
            except Exception:
                pass
        positionable = getattr(view, "is_uv_positionable", None)
        if callable(positionable):
            try:
                if not bool(positionable(uv)):
                    return "not_positionable"
            except Exception:
                pass
        if for_unit:
            occupied = getattr(view, "has_unit_at", None)
            if callable(occupied):
                try:
                    if bool(occupied(uv)):
                        return "occupied_by_unit"
                except Exception:
                    pass
            else:
                occupant = getattr(view, "get_unit_id_at", None)
                if callable(occupant):
                    try:
                        if occupant(uv) is not None:
                            return "occupied_by_unit"
                    except Exception:
                        pass
        else:
            occupied_hq = getattr(view, "has_hq_at", None)
            if callable(occupied_hq):
                try:
                    if bool(occupied_hq(uv)):
                        return "occupied_by_hq"
                except Exception:
                    pass
        return None

    seen: set[tuple[str, int]] = set()
    for want_units in (False, True):
        for is_phasing in (True, False):
            try:
                info = (
                    view.enroute_units_all_turns(is_phasing)
                    if want_units
                    else view.enroute_hqs_all_turns(is_phasing)
                )
                items = list(info.iter_data()) if hasattr(info, "iter_data") else list(info or [])
            except Exception:
                items = []
                if is_phasing:
                    result["checked"] = False
            for item in items:
                obj = getattr(item, "unit" if want_units else "hq", None)
                if obj is None:
                    continue
                try:
                    oid = int(obj.id)
                    own = str(getattr(obj, "faction", "")) == str(view.view_faction)
                except Exception:
                    continue
                bucket = (
                    ("units" if own else "enemy_units")
                    if want_units
                    else ("hqs" if own else "enemy_hqs")
                )
                marker = (bucket, oid)
                if marker in seen:
                    continue
                seen.add(marker)
                allow = bool(getattr(item, "allow", False)) if own else False
                positions: list[tuple[int, int]] = []
                positions_checked = True
                if own and allow:
                    try:
                        raw_positions = (
                            view.enroute_unit_positions(oid)
                            if want_units
                            else view.enroute_hq_positions(oid)
                        )
                        positions = _position_tuples(raw_positions)
                    except Exception:
                        result["checked"] = False
                        positions_checked = False
                record: dict[str, Any] = {
                    "id": oid,
                    "name": _loc(app, getattr(obj, "name_brief", None)),
                    "faction": str(getattr(obj, "faction", "")),
                    "type": _jsonable(getattr(obj, "type", None)),
                    "template": _jsonable(getattr(obj, "template", None)),
                    "delay": _jsonable(getattr(item, "delay", None)),
                    "deployable_now": allow,
                }
                if own:
                    legal_positions: list[list[int]] = []
                    rejected: list[dict[str, Any]] = []
                    if allow:
                        for position in positions:
                            rejection = screen_position(position, for_unit=want_units)
                            if rejection is None:
                                legal_positions.append(list(position))
                            else:
                                rejected.append(
                                    {"to": list(position), "reason": rejection}
                                )
                    record["positions"] = legal_positions
                    record["deployable_now"] = bool(allow and legal_positions)
                    if allow and positions_checked and not legal_positions:
                        record["no_arrival_position"] = True
                    if rejected:
                        record["filtered_out_positions"] = rejected
                if not want_units:
                    record["general"] = _loc(
                        app,
                        getattr(
                            getattr(obj, "general_data", None),
                            "name_brief",
                            getattr(obj, "general", None),
                        ),
                    )
                else:
                    try:
                        record["steps"] = _jsonable(getattr(obj, "act_st", None))
                        record["steps_max"] = _jsonable(getattr(obj, "max_st", None))
                    except Exception:
                        pass
                result[bucket].append(record)
    for group in ("hqs", "units", "enemy_hqs", "enemy_units"):
        result[group].sort(key=lambda entry: (int(entry["delay"] or 0), int(entry["id"])))
    return result


def list_hqs(app: Any, seat: str) -> dict[str, Any]:
    ctrl, view = _require_agent_turn(app, seat, allow_finished=True)
    records = [_hq_summary(app, view, hq) for hq in _direct_hqs(view)]
    enroute = _enroute_inventory(app, view)
    waiting = [{**record, "status": "enroute"} for record in enroute["hqs"]]
    records.extend(waiting)
    records.sort(key=lambda item: item["id"])
    return {
        "count": len(records),
        "on_map_count": len(records) - len(waiting),
        "enroute_count": len(waiting),
        "headquarters": records,
        "enroute_units": enroute["units"],
        "enemy_enroute_hqs": enroute["enemy_hqs"],
        "enemy_enroute_units": enroute["enemy_units"],
        "notice": (
            "Entries with status='enroute' are friendly HQs that have not entered the map yet; "
            "when deployable_now is true their positions are legal arrival hexes. "
            "Use uoc2_get_hq_options or uoc2_get_strategic_options for ready-to-pass enroute_hq actions. "
            "enemy_enroute_hqs/enemy_enroute_units are the opponent's visible arrival schedule and are informational only."
            if waiting or enroute["enemy_hqs"] or enroute["enemy_units"]
            else None
        ),
        "revision": _revision(view),
    }


def _iter_fp_items(fp: Any) -> list[Any]:
    if fp is None or not hasattr(fp, "iter_data"):
        return []
    try:
        return list(fp.iter_data())
    except Exception:
        return []


def _option_public(**fields: Any) -> dict[str, Any]:
    return _jsonable(fields)


def _normalise_option_selection(
    kind: Any = None, group: Any = None, offset: Any = 0, limit: Any = None
) -> tuple[str | None, str | None, int, int | None]:
    """Validate optional narrowing/paging arguments shared by option listings."""
    kind_value: str | None = None
    group_value: str | None = None
    if kind is not None:
        if not isinstance(kind, str) or not kind.strip():
            raise DomainError("invalid_argument", "kind must be a non-empty action-kind string.")
        kind_value = kind.strip()
    if group is not None:
        if not isinstance(group, str) or not group.strip():
            raise DomainError("invalid_argument", "group must be a non-empty option-group string.")
        group_value = group.strip()
    try:
        offset_value = int(offset if offset is not None else 0)
    except (TypeError, ValueError) as exc:
        raise DomainError("invalid_argument", "offset must be a non-negative integer.") from exc
    if offset_value < 0:
        raise DomainError("invalid_argument", "offset must be a non-negative integer.")
    limit_value: int | None = None
    if limit is not None:
        try:
            limit_value = int(limit)
        except (TypeError, ValueError) as exc:
            raise DomainError("invalid_argument", "limit must be between 1 and 500.") from exc
        if not 1 <= limit_value <= 500:
            raise DomainError("invalid_argument", "limit must be between 1 and 500.")
    return kind_value, group_value, offset_value, limit_value


def _slice_public_options(
    options: list[dict[str, Any]],
    *,
    kind: str | None,
    offset: int,
    limit: int | None,
) -> tuple[list[dict[str, Any]], int, int | None]:
    available = sorted({str(item.get("kind", "")) for item in options})
    if kind is not None and kind not in available:
        raise DomainError(
            "invalid_argument",
            f"kind {kind!r} is not currently available; choose one of {available}.",
        )
    matched = [
        item for item in options if kind is None or str(item.get("kind", "")) == kind
    ]
    page = matched[offset:offset + limit] if limit is not None else matched[offset:]
    end = offset + len(page)
    next_offset = end if end < len(matched) else None
    return page, len(matched), next_offset


def _security_unit_internal_options(
    view: Any,
    hid: int,
    entry: Any,
    *,
    diagnostics: list[dict[str, Any]] | None = None,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Enumerate security-unit creation through the HQ's own force-pool helpers."""
    options: list[dict[str, Any]] = []
    unsupported: list[str] = []

    def failed(query: str, exc: Exception) -> None:
        if diagnostics is not None:
            diagnostics.append({"kind": "security_unit", "query": query, "error": f"{type(exc).__name__}: {exc}"})

    try:
        by_nationality = view.hq_security_unit_steps(hid)
    except Exception as exc:
        failed("hq_security_unit_steps", exc)
        by_nationality = None
    if not by_nationality:
        return options, unsupported
    try:
        items = sorted(by_nationality.items())
    except Exception as exc:
        failed("hq_security_unit_steps.items", exc)
        return options, ["security_unit"]
    for nationality, raw_max in items:
        try:
            max_steps = int(raw_max)
        except (TypeError, ValueError):
            unsupported.append("security_unit")
            continue
        if max_steps < 1:
            continue
        try:
            name_brief, name_full = view.get_security_unit_next_names(nationality)
            unit_type = str(view.get_security_unit_type(nationality))
        except Exception as exc:
            failed("get_security_unit_next_names/type", exc)
            unsupported.append("security_unit")
            continue
        for steps in range(1, max_steps + 1):
            try:
                uvs = sorted(view.hq_security_unit_uvs(hid, steps) or [])
            except Exception as exc:
                failed("hq_security_unit_uvs", exc)
                uvs = []
            for uv in uvs:
                public = {
                    "kind": "security_unit",
                    "hq_id": int(hid),
                    "cp_cost": _jsonable(getattr(entry, "cost", None)),
                    "nationality": str(nationality),
                    "to": list(_edge_uv(uv)),
                    "steps": int(steps),
                    "unit_type": unit_type,
                }
                options.append(
                    {
                        "public": public,
                        "fn_name": "action_security_unit",
                        "args": (
                            int(hid),
                            str(nationality),
                            _edge_uv(uv),
                            int(steps),
                            name_brief,
                            name_full,
                        ),
                    }
                )
    return options, unsupported


def _normalise_native_uvt(value: Any) -> tuple[int, int, int] | None:
    """Validate the exact integer triple accepted by native action schemas."""
    if value is None or isinstance(value, (str, bytes)):
        return None
    try:
        parts = list(value)
    except TypeError:
        return None
    if len(parts) != 3:
        return None
    normalized: list[int] = []
    for part in parts:
        if isinstance(part, bool):
            return None
        try:
            if hasattr(part, "item"):
                part = part.item()
            numeric = float(part)
        except (TypeError, ValueError, OverflowError):
            return None
        if not math.isfinite(numeric) or not numeric.is_integer() or numeric < 0:
            return None
        normalized.append(int(numeric))
    if normalized[2] not in (0, 1, 2):
        return None
    return normalized[0], normalized[1], normalized[2]


def _native_bridge_uvt(view: Any, position: Any) -> tuple[int, int, int] | None:
    """Convert native HQ bridge positions to the integer uvt action argument.

    HQState gives ``(bridge.position, river_type)``: the first member is the
    bridge's world coordinate and the second is NOT a direction.  MCP falsely
    passed that whole pair as uvt.  The native UI converts bridge.position
    through VectorMap.hexmap.coordinate_to_uvt before signaling the action.
    Accept an already-converted uvt pair as well for compatibility with the
    GameData adapter and older test doubles.
    """
    direct = _normalise_native_uvt(position)
    if direct is not None:
        return direct
    try:
        parts = list(position)
    except TypeError:
        return None
    if len(parts) != 2:
        return None
    embedded = _normalise_native_uvt(parts[0])
    if embedded is not None:
        return embedded
    coordinate = parts[0]
    owners = (
        getattr(view, "vector_map", None),
        getattr(getattr(view, "_game", None), "vector_map", None),
        getattr(view, "_gamelike", None),
        getattr(view, "_game", None),
        getattr(view, "game_proxy", None),
        view,
    )
    for owner in owners:
        if owner is None:
            continue
        providers = (getattr(owner, "hexmap", None), getattr(owner, "vector_map", None), owner)
        for provider in providers:
            if provider is None:
                continue
            convert = getattr(provider, "coordinate_to_uvt", None)
            if not callable(convert):
                continue
            try:
                converted = _normalise_native_uvt(convert(coordinate))
            except Exception:
                continue
            if converted is not None:
                return converted
    return None


def _hq_internal_options(
    view: Any,
    hid: int,
    *,
    diagnostics: list[dict[str, Any]] | None = None,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Return public action descriptors plus raw GameProxy call arguments."""
    hq = view.get_hq(hid)
    if hq is None or hq.faction != view.view_faction:
        raise DomainError("hq_not_found", f"Headquarters {hid} is not visible to your seat.")
    internal: list[dict[str, Any]] = []
    unsupported: list[str] = []

    def failed(kind: str, query: str, exc: Exception) -> None:
        if diagnostics is not None:
            diagnostics.append(
                {"kind": str(kind), "query": str(query), "error": f"{type(exc).__name__}: {exc}"}
            )

    def add(public: dict[str, Any], fn_name: str, *args: Any) -> None:
        internal.append({"public": public, "fn_name": "action_" + fn_name, "args": tuple(args)})

    def enough_cp(action_name: str) -> bool:
        try:
            return bool(view.hq_enough_cp_for_action(hid, action_name))
        except Exception as exc:
            failed(action_name, "hq_enough_cp_for_action", exc)
            return False

    entries: dict[str, Any] = {}
    for branch in getattr(hq, "branches", {}).values():
        for entry in branch:
            entries[str(entry.action)] = entry

    def enabled(name: str) -> tuple[bool, Any]:
        entry = entries.get(name)
        if entry is None:
            return False, None
        if not enough_cp(name):
            return False, entry
        sp = getattr(entry, "sp_avail", None)
        if sp is not None and int(sp) <= 0:
            return False, entry
        return True, entry

    def public_base(kind: str, entry: Any) -> dict[str, Any]:
        return {"kind": kind, "hq_id": int(hid), "cp_cost": _jsonable(getattr(entry, "cost", None))}

    def units_for(kind: str, method_name: str) -> list[int]:
        try:
            values = getattr(view, method_name)(hid)
            return [int(value) for value in (values or [])]
        except Exception as exc:
            failed(kind, method_name, exc)
            return []

    def simple_units(kind: str, method_name: str) -> None:
        ok, entry = enabled(kind)
        if not ok:
            return
        for uid in units_for(kind, method_name):
            add({**public_base(kind, entry), "unit_id": uid}, kind, hid, uid)

    simple_units("no_retreat", "hq_no_retreat_units")
    simple_units("entrenchment", "hq_entrenchment_units")
    simple_units("rearguard", "hq_rearguard_units")
    simple_units("elastic_defense", "hq_elastic_defense_units")
    simple_units("supply_emergency", "hq_suppliable_units")
    simple_units("supply_dump", "hq_supply_dump_units")
    simple_units("motor_pool", "hq_motor_poolable_units")

    for kind, units_method, enemies_method in (
        ("pindown", "hq_pindown_units", "hq_pindown_enemies"),
        ("set_piece_attack", "hq_set_piece_attack_units", "hq_set_piece_attack_enemies"),
        ("suppressive_fire", "hq_suppressive_fire_units", "hq_suppressive_fire_enemies"),
        ("assault_crossing", "hq_assault_crossing_units", "hq_assault_crossing_enemies"),
    ):
        ok, entry = enabled(kind)
        if not ok:
            continue
        for uid in units_for(kind, units_method):
            try:
                targets = getattr(view, enemies_method)(hid, uid) or []
            except Exception as exc:
                failed(kind, enemies_method, exc)
                targets = []
            for target in targets:
                try:
                    target_id = int(target.id) if hasattr(target, "id") else int(target)
                except Exception:
                    continue
                add(
                    {**public_base(kind, entry), "unit_id": uid, "target_id": target_id},
                    kind,
                    hid,
                    uid,
                    target_id,
                )

    for kind, units_method, positions_method in (
        ("recon_in_force", "hq_recon_in_force_units", "hq_unit_recon_in_force_positions"),
        ("river_crossing", "hq_river_crossing_units", "hq_unit_river_crossing_positions"),
    ):
        ok, entry = enabled(kind)
        if not ok:
            continue
        for uid in units_for(kind, units_method):
            try:
                positions = getattr(view, positions_method)(hid, uid) or []
            except Exception as exc:
                failed(kind, positions_method, exc)
                positions = []
            for position in positions:
                uv = _edge_uv(position)
                add(
                    {**public_base(kind, entry), "unit_id": uid, "to": list(uv)},
                    kind,
                    hid,
                    uid,
                    uv,
                )

    for kind, positions_method in (
        ("bridge_repair", "hq_bridge_repair_positions"),
        ("bridge_destroy", "hq_bridge_destroy_positions"),
        ("bridge_create", "hq_bridge_create_positions"),
    ):
        ok, entry = enabled(kind)
        if not ok:
            continue
        try:
            positions = getattr(view, positions_method)(hid) or []
        except Exception as exc:
            failed(kind, positions_method, exc)
            positions = []
        for index, position in enumerate(positions):
            uvt = _native_bridge_uvt(view, position)
            if uvt is None:
                failed(
                    kind,
                    f"{positions_method}[{index}]",
                    ValueError("could not normalize native bridge position to integer [u,v,direction] uvt"),
                )
                continue
            add(
                {**public_base(kind, entry), "uvt": list(uvt)},
                kind,
                hid,
                uvt,
            )

    # Personnel/equipment pool actions: ask ForcePoolInfo for its stable choice
    # identifiers, then ask HQState for the real, current eligible unit IDs.
    ok, entry = enabled("reorg")
    if ok:
        try:
            fp = view.hq_reorg_this_turn(hid)
        except Exception as exc:
            failed("reorg", "hq_reorg_this_turn", exc)
            fp = None
        for item in _iter_fp_items(fp):
            if not bool(getattr(item, "allow", False)):
                continue
            identifier = str(item.ident)
            try:
                unit_ids = view.hq_reorgable_units(hid, identifier) or []
            except Exception as exc:
                failed("reorg", "hq_reorgable_units", exc)
                unit_ids = []
            for uid in unit_ids:
                add(
                    {
                        **public_base("reorg", entry),
                        "unit_id": int(uid),
                        "fp_identifier": identifier,
                    },
                    "reorg",
                    hid,
                    int(uid),
                    identifier,
                )

    ok, entry = enabled("transfer")
    if ok:
        try:
            fp = view.hq_transferable_possible_all(hid)
        except Exception as exc:
            failed("transfer", "hq_transferable_possible_all", exc)
            fp = None
        for item in _iter_fp_items(fp):
            if not bool(getattr(item, "allow", False)):
                continue
            identifier = str(item.ident)
            try:
                from_ids = view.hq_transferable_units(hid, identifier) or []
            except Exception as exc:
                failed("transfer", "hq_transferable_units", exc)
                from_ids = []
            for from_id in from_ids:
                try:
                    to_ids = view.hq_transferable_to_units(hid, int(from_id), identifier) or []
                except Exception as exc:
                    failed("transfer", "hq_transferable_to_units", exc)
                    to_ids = []
                for to_id in to_ids:
                    add(
                        {
                            **public_base("transfer", entry),
                            "unit_id": int(from_id),
                            "to_unit_id": int(to_id),
                            "fp_identifier": identifier,
                        },
                        "transfer",
                        hid,
                        int(from_id),
                        int(to_id),
                        identifier,
                    )

    ok, entry = enabled("deploy")
    if ok:
        try:
            fp = view.hq_deploy_this_turn(hid)
        except Exception as exc:
            failed("deploy", "hq_deploy_this_turn", exc)
            fp = None
        for item in _iter_fp_items(fp):
            if not bool(getattr(item, "allow", False)):
                continue
            identifier = str(item.ident)
            try:
                unit_ids = view.hq_deployable_units(hid, identifier) or []
            except Exception as exc:
                failed("deploy", "hq_deployable_units", exc)
                unit_ids = []
            for uid in unit_ids:
                add(
                    {
                        **public_base("deploy", entry),
                        "unit_id": int(uid),
                        "fp_identifier": identifier,
                    },
                    "deploy",
                    hid,
                    int(uid),
                    identifier,
                )

    ok, entry = enabled("security_unit")
    if ok:
        security_options, security_unsupported = _security_unit_internal_options(
            view, hid, entry, diagnostics=diagnostics
        )
        internal.extend(security_options)
        unsupported.extend(security_unsupported)

    # A free HQ relocation is not a staff-branch entry in game data.
    try:
        if bool(view.hq_move_possible(hid)):
            for position in view.hq_move_positions(hid) or []:
                uv = _edge_uv(position)
                add(
                    {"kind": "hq_move", "hq_id": int(hid), "to": list(uv)},
                    "hq_move",
                    hid,
                    uv,
                )
    except Exception as exc:
        failed("hq_move", "hq_move_possible/positions", exc)

    # Deduplicate while keeping a stable deterministic order.
    seen: set[str] = set()
    unique: list[dict[str, Any]] = []
    for item in internal:
        variant = _hq_action_variant(hq, str(item["public"].get("kind", "")))
        if variant:
            item["public"]["action_variant"] = variant
        marker = json.dumps(item["public"], sort_keys=True, ensure_ascii=False)
        if marker in seen:
            continue
        seen.add(marker)
        unique.append(item)
    return unique, unsupported


def get_hq_options(
    app: Any,
    seat: str,
    hq_id: int,
    *,
    kind: Any = None,
    offset: Any = 0,
    limit: Any = None,
) -> dict[str, Any]:
    kind_value, _group_value, offset_value, limit_value = _normalise_option_selection(
        kind, offset=offset, limit=limit
    )
    ctrl, view = _require_agent_turn(app, seat)
    hq = view.get_hq(int(hq_id))
    if hq is None or hq.faction != view.view_faction:
        waiting = _enroute_inventory(app, view)["hqs"]
        entry = next((item for item in waiting if int(item["id"]) == int(hq_id)), None)
        if entry is not None:
            all_options = [
                {
                    "kind": "enroute_hq",
                    "hq_id": int(entry["id"]),
                    "to": list(position),
                    "name": entry["name"],
                    "delay": entry["delay"],
                }
                for position in (entry["positions"] if entry["deployable_now"] else [])
            ]
            for option in all_options:
                _issue_option_id(view, seat, option)
            options, matching, next_offset = _slice_public_options(
                all_options, kind=kind_value, offset=offset_value, limit=limit_value
            )
            return {
                "hq": {**entry, "status": "enroute"},
                "enroute": True,
                "branches": [],
                "options": options,
                "option_count": len(options),
                "total_option_count": len(all_options),
                "matching_option_count": matching,
                "has_more": next_offset is not None,
                "next_offset": next_offset,
                "filters": {
                    "kind": kind_value,
                    "offset": offset_value,
                    "limit": limit_value,
                },
                "unsupported_available_actions": [],
                "query_errors": [],
                "option_status": "ok",
                "empty_reason": None if all_options else "no_legal_enroute_arrivals",
                "notice": (
                    "This friendly HQ is waiting to enter the map. Its ready-to-pass arrival "
                    "actions are in options; once deployed, re-query its on-map HQ options."
                    if options
                    else (
                        "This friendly HQ is enroute but is not deployable this turn."
                        if not all_options
                        else "No option in this page/filter; inspect next_offset or the available kinds."
                    )
                ),
                "revision": _revision(view),
            }
        raise DomainError("hq_not_found", f"Headquarters {hq_id} is not visible to your seat.")
    query_errors: list[dict[str, Any]] = []
    try:
        internal, unsupported = _hq_internal_options(view, int(hq_id), diagnostics=query_errors)
    except TypeError:
        # Compatibility with pre-v0.4 two-argument test doubles.
        internal, unsupported = _hq_internal_options(view, int(hq_id))
    branches = []
    for branch_name, entries in getattr(hq, "branches", {}).items():
        for entry in entries:
            branches.append(
                {
                    "branch": str(branch_name),
                    "action": str(entry.action),
                    "cp_cost": _jsonable(getattr(entry, "cost", None)),
                    "level_required": _jsonable(getattr(entry, "level", None)),
                    "uses_left": _jsonable(getattr(entry, "sp_avail", None)),
                }
            )
    all_options = [item["public"] for item in internal]
    for option in all_options:
        _issue_option_id(view, seat, option)
    public_options, matching, next_offset = _slice_public_options(
        all_options, kind=kind_value, offset=offset_value, limit=limit_value
    )
    return {
        "hq": _hq_summary(app, view, hq),
        "branches": branches,
        "branch_levels": _jsonable(getattr(hq, "branch_levels", {})),
        "action_flags": _hq_action_variants(hq),
        "options": public_options,
        "option_count": len(public_options),
        "total_option_count": len(all_options),
        "matching_option_count": matching,
        "has_more": next_offset is not None,
        "next_offset": next_offset,
        "filters": {
            "kind": kind_value,
            "offset": offset_value,
            "limit": limit_value,
        },
        "unsupported_available_actions": unsupported,
        "query_errors": query_errors,
        "option_status": (
            "ok" if not query_errors else ("partial" if all_options else "native_query_failed")
        ),
        "empty_reason": (
            None
            if all_options
            else (
                "native_query_failed"
                if query_errors
                else ("only_unsupported_actions" if unsupported else "no_legal_options")
            )
        ),
        "revision": _revision(view),
    }


def _full_terrain_data(view: Any) -> dict[tuple[int, int], Any]:
    """Return every allocated terrain tile, not only native terrain features.

    Game.get_terrain_data() is a filtered presentation helper: internally it
    asks VectorMap for non-clear/non-sea terrain and then adds forts and
    weather/ruin name changes.  Treating that sparse feature dictionary as a
    complete map made default CLR tiles (including tiles occupied by units)
    look nonexistent.  Keep the native presence objects because they carry
    the current fort/weather-aware names, and fill their omitted coordinates
    from the underlying complete terrain allocation.
    """
    tiles: dict[tuple[int, int], Any] = {}
    for key, data in (view.get_terrain_data() or {}).items():
        uv = _as_uv(key)
        if uv is not None:
            tiles[(uv[0], uv[1])] = data
    backend = _native_terrain_backend(view)
    get_full = getattr(backend, "_get_terrain_data", None) if backend is not None else None
    get_array = getattr(backend, "get_terrain", None) if backend is not None else None
    if not callable(get_full) or not callable(get_array):
        return tiles
    try:
        # Passing no uvs asks the native helper for its allocated hex range.
        # The false predicate keeps clear, sea and every other terrain type.
        complete = get_full(get_array(), lambda _terrain_value: False)
    except Exception:
        # The sparse result is still real native data.  Never fail a read or
        # invent symbols if this optional complete-layer probe is unavailable.
        return tiles
    if not isinstance(complete, dict):
        return tiles
    for key, base_data in complete.items():
        uv = _as_uv(key)
        if uv is None:
            continue
        coordinate = (uv[0], uv[1])
        existing = tiles.get(coordinate)
        base_name = getattr(base_data, "terrain_name", None)
        if existing is None:
            tiles[coordinate] = base_data
        elif getattr(existing, "terrain_name", None) in (None, "") and base_name not in (None, ""):
            # Game.get_terrain_data() inserts a fort-only placeholder with
            # terrain_name=None for a default-clear tile.  Preserve its fort
            # while restoring the actual terrain name without mutating native
            # game objects returned by that helper.
            try:
                merged = copy.copy(existing)
                merged.terrain_name = base_name
                tiles[coordinate] = merged
            except Exception:
                tiles[coordinate] = base_data
    return tiles


def get_map(app: Any, seat: str, bbox: list[int] | None = None, *, rich: bool = False) -> dict[str, Any]:
    ctrl, view = _require_agent_turn(app, seat, allow_finished=True)
    area = None
    if bbox is not None:
        if not isinstance(bbox, (list, tuple)) or len(bbox) != 4:
            raise DomainError("invalid_argument", "bbox must be [u_min, v_min, u_max, v_max].")
        area = tuple(int(value) for value in bbox)
        if area[0] > area[2] or area[1] > area[3]:
            raise DomainError("invalid_argument", "bbox minimums must not exceed maximums.")
    tiles = []
    terrain = _full_terrain_data(view)
    for key, data in sorted(terrain.items(), key=lambda item: (item[0][1], item[0][0])):
        u, v = int(key[0]), int(key[1])
        if area is not None and not (area[0] <= u <= area[2] and area[1] <= v <= area[3]):
            continue
        tile: dict[str, Any] = {
            "uv": [u, v],
            "terrain": str(getattr(data, "terrain_name", "")),
        }
        fort = getattr(data, "fort", None)
        if fort is not None:
            tile["fort"] = _jsonable(fort)
        try:
            owner_raw = view.get_uv_owner((u, v))
            tile["owner"] = _jsonable(owner_raw)
            owner_faction = _owner_faction(view, owner_raw)
            if owner_faction is not None:
                tile["owner_faction"] = owner_faction
        except Exception:
            pass
        if rich:
            raw = _jsonable(data)
            if isinstance(raw, dict):
                for key, value in raw.items():
                    tile.setdefault(str(key), value)
            else:
                tile["native_fields"] = raw
        tiles.append(tile)
    result = {
        "bbox": list(area) if area is not None else None,
        "tile_count": len(tiles),
        "tiles": tiles,
        "note": "Terrain codes and current political ownership. Unit visibility is provided separately by uoc2_list_units.",
        "rich": bool(rich),
        "revision": _revision(view),
    }
    if rich:
        try:
            raw_transport = _collect_transport(view)
            selected_edges: dict[str, list[dict[str, Any]]] = {}
            for network in ("roads", "rail", "rivers", "functional_bridges"):
                edges = raw_transport[network]
                if area is not None:
                    edges = [
                        edge
                        for edge in edges
                        if any(
                            isinstance(edge.get(field), list)
                            and area[0] <= int(edge[field][0]) <= area[2]
                            and area[1] <= int(edge[field][1]) <= area[3]
                            for field in ("from", "to")
                        )
                    ]
                selected_edges[network] = edges
            result["transport"] = {
                "available": raw_transport["available"],
                "counts": {network: len(edges) for network, edges in selected_edges.items()},
                **selected_edges,
                "edge_format": (
                    "Native VectorMap side data. from/to are adjacent [u,v] hexes, direction is "
                    "uvt[2], uvt is [u,v,direction]; rivers carry kind (minor/major/wadi/"
                    "impassable/ridge/escarpment). functional_bridges is the current usable set, "
                    "not the historical bridge inventory."
                ),
            }
        except Exception as exc:
            result["transport"] = {
                "available": {},
                "error": f"{type(exc).__name__}: {exc}",
            }
    return result


_SITUATION_TERRAIN_CODES = {
    "~": "water",
    "T": "forest or woods",
    "#": "urban, city or town",
    "r": "native CDES: ruins when the game marks a city destroyed (coastal CDES is also possible; raw code is kept)",
    "b": "bocage",
    "t": "tundra",
    "^": "hills or mountains",
    "%": "marsh, swamp or frozen swamp",
    ":": "sand, desert or beach",
    ".": "open terrain",
    "?": "unmapped terrain symbol (raw native code is retained in rich map/notable_hexes)",
}


def _terrain_symbol(name: Any) -> str:
    """Stable one-character terrain symbol for the text situation sketch."""
    text = str(name or "").strip().lower()
    # Native map data uses short codes (Game.get_terrain_data also turns a
    # snow-covered swamp into FSWP and a ruined city into CDES at runtime).
    native_codes = {
        "coast": "~",
        "sea": "~",
        "clr": ".",
        "des": ":",
        "dun": ":",
        "tun": "t",
        "boc": "b",
        "swp": "%",
        "fswp": "%",
        "sal": "%",
        "for": "T",
        "hil": "^",
        "mtn": "^",
        "alp": "^",
        "cty": "#",
        "cdes": "r",
        "ctun": ":",
    }
    if text in native_codes:
        return native_codes[text]
    if any(word in text for word in ("water", "ocean", "sea")):
        return "~"
    if any(word in text for word in ("forest", "wood", "jungle")):
        return "T"
    if any(word in text for word in ("urban", "city", "town", "village")):
        return "#"
    if any(word in text for word in ("mountain", "hill")):
        return "^"
    if any(word in text for word in ("marsh", "swamp", "bog")):
        return "%"
    if any(word in text for word in ("desert", "sand", "beach")):
        return ":"
    if any(word in text for word in ("clear", "open", "plain", "grass", "field")):
        return "."
    return "?"


_RIVER_KIND_NAMES = {
    1: "minor",
    2: "major",
    3: "wadi",
    4: "impassable",
    5: "ridge",
    6: "escarpment",
}

_WEATHER_SYMBOLS = {
    "mud": "M",
    "snow": "S",
    "rain": "R",
    "storm": "!",
    "fog": "F",
    "dust": "D",
    "heat": "H",
}


def _weather_symbol(weather: Any) -> str:
    text = str(weather or "").strip().lower()
    if not text or text in {"clear", "dry", "none"}:
        return "."
    for needle, symbol in _WEATHER_SYMBOLS.items():
        if needle in text:
            return symbol
    alnum = [ch for ch in text.upper() if ch.isalnum()]
    return alnum[0] if alnum else "W"


def _fort_active(value: Any) -> bool:
    try:
        return bool(value)
    except Exception:
        return False


def _fort_symbol(value: Any) -> str:
    if value is None or value is False or value == 0 or value == "":
        return "."
    if isinstance(value, str):
        text = value.strip().lower()
        if text in {"destroyed", "ruined", "inactive", "damaged"}:
            return "x"
        if text in {"intact", "active"}:
            return "F"
        if not text:
            return "."
    elif not _fort_active(value):
        return "."
    if isinstance(value, bool):
        return "F"
    try:
        number = int(value)
    except (TypeError, ValueError):
        return "F"
    if 1 <= number <= 9:
        return str(number)
    return "F"


def _facility_record(app: Any, item: Any) -> Any:
    raw = _jsonable(item)
    if isinstance(raw, dict):
        for key in ("name_brief", "name_full", "name", "title", "subtitle"):
            try:
                value = getattr(item, key, None)
            except Exception:
                value = None
            if value is not None:
                raw[f"{key}_text"] = _loc(app, value)
        return raw
    return raw


def _collect_uvs(value: Any, depth: int = 0) -> set[tuple[int, int]]:
    """Extract coordinate pairs from native facility payloads without guessing."""
    if depth > 6:
        return set()
    if hasattr(value, "tolist"):
        try:
            value = value.tolist()
        except Exception:
            pass
    if isinstance(value, (list, tuple)):
        pair = _as_uv(value)
        if pair is not None:
            return {(pair[0], pair[1])}
    result: set[tuple[int, int]] = set()
    if isinstance(value, dict):
        for key, item in value.items():
            result.update(_collect_uvs(key, depth + 1))
            result.update(_collect_uvs(item, depth + 1))
    elif isinstance(value, (list, tuple, set)):
        for item in value:
            result.update(_collect_uvs(item, depth + 1))
    elif hasattr(value, "__dict__"):
        for key, item in vars(value).items():
            if not str(key).startswith("_"):
                result.update(_collect_uvs(item, depth + 1))
    return result


def _normalise_situation_overlays(overlays: Any) -> list[str]:
    allowed = ("movement", "supply")
    if overlays is None:
        return []
    if isinstance(overlays, str):
        overlays = [overlays]
    if not isinstance(overlays, (list, tuple)):
        raise DomainError("invalid_argument", f"overlays must be a list drawn from {list(allowed)}.")
    chosen: list[str] = []
    for item in overlays:
        value = str(item)
        if value not in allowed:
            raise DomainError("invalid_argument", f"overlays must be a list drawn from {list(allowed)}.")
        if value not in chosen:
            chosen.append(value)
    return chosen


def _native_ui_messages(app: Any) -> dict[str, Any]:
    """Return the transient messages currently displayed in the native feed.

    GameWorldCtrl.msg_ctrl.messages is the list used by the native bottom-left
    message controller.  It is an on-screen queue, not a permanent battle log:
    dismissed entries cannot be recovered, so the response never claims to be
    a complete history.
    """
    ctrl = getattr(app, "ctrl", None)
    world_ctrl = getattr(ctrl, "world_ctrl", None)
    msg_ctrl = getattr(world_ctrl, "msg_ctrl", None)
    if msg_ctrl is None:
        return {
            "available": False,
            "reason": "Native MessageCtrl is not present for this screen.",
            "items": [],
        }
    try:
        native_messages = list(getattr(msg_ctrl, "messages", None) or [])
    except Exception as exc:
        return {
            "available": False,
            "reason": f"Could not read native message list: {type(exc).__name__}: {exc}",
            "items": [],
        }
    items: list[dict[str, Any]] = []
    for message in native_messages:
        kwargs = getattr(message, "kwargs", None)
        text = None
        metadata: dict[str, Any] = {}
        if isinstance(kwargs, dict):
            text = kwargs.get("text") or kwargs.get("message") or kwargs.get("title")
            for key, value in kwargs.items():
                if key in {"text", "message", "title"}:
                    continue
                if value is None or isinstance(value, (str, int, float, bool)):
                    if isinstance(value, str) and len(value) > 300:
                        value = value[:297] + "..."
                    metadata[str(key)] = value
                elif isinstance(value, (list, tuple)) and len(value) <= 8 and all(
                    isinstance(v, (str, int, float, bool, type(None))) for v in value
                ):
                    metadata[str(key)] = list(value)
        record: dict[str, Any] = {
            "text": _jsonable(text),
            "msg_type": _jsonable(getattr(message, "msg_type", None)),
            "msg_id": _jsonable(getattr(message, "msg_id", None)),
        }
        if metadata:
            record["metadata"] = metadata
        items.append(record)
    return {
        "available": True,
        "source": "GameWorldCtrl.msg_ctrl.messages (native bottom-left message controller)",
        "count": len(items),
        "items": items,
        "note": (
            "Only native messages still displayed at the moment of this read. "
            "Expired/dismissed UI messages are not retained by MessageCtrl."
        ),
    }


def _native_map_backend(view: Any) -> Any | None:
    """Find the game object that owns the native map-edge query methods."""
    candidates = (
        getattr(view, "vector_map", None),
        getattr(getattr(view, "_game", None), "vector_map", None),
        getattr(view, "_gamelike", None),
        getattr(view, "_game", None),
        view,
    )
    for obj in candidates:
        if obj is None:
            continue
        if any(
            callable(getattr(obj, name, None))
            for name in (
                "is_road_between",
                "is_rail_between",
                "get_traffic_between",
                "river_type_between",
                "is_river_between",
            )
        ):
            return obj
    return None


def _native_terrain_backend(view: Any) -> Any | None:
    """Find the vector-map object that owns the full terrain allocation."""
    candidates = (
        getattr(view, "vector_map", None),
        getattr(getattr(view, "_game", None), "vector_map", None),
        getattr(view, "_gamelike", None),
        getattr(view, "_game", None),
        view,
    )
    for obj in candidates:
        if obj is None:
            continue
        if callable(getattr(obj, "_get_terrain_data", None)) and callable(
            getattr(obj, "get_terrain", None)
        ):
            return obj
    return None


def _owner_faction(view: Any, owner: Any) -> str | None:
    """Map the native integer owner phase index back to its faction name.

    ``Game.own`` is a NumPy phase-index array (allies=0, axis=1 here), not a
    string and not a faction-specific flag.  The old ``str(owner) ==
    view.view_faction`` checks therefore never matched any real hex.
    """
    if owner is None:
        return None
    index: int | None = None
    if not isinstance(owner, str):
        try:
            index = int(owner)
        except (TypeError, ValueError):
            index = None
    if index is not None:
        try:
            sequence = getattr(view, "turn_seq", None)
            if not sequence:
                sequence = getattr(getattr(view, "_game", None), "turn_seq", None)
            if sequence is not None and 0 <= index < len(sequence):
                return str(sequence[index])
        except Exception:
            pass
        try:
            if index == int(getattr(view, "viewer_id", -1)):
                return str(view.view_faction)
        except Exception:
            pass
        return None
    text = str(owner).strip()
    if not text:
        return None
    lowered = text.lower()
    if lowered in {"none", "neutral", "0x00", "255"}:
        return None
    return text


def _owner_matches_view(view: Any, owner: Any) -> bool:
    """Whether a native ownership value belongs to the fixed viewing seat."""
    if owner is None:
        return False
    if not isinstance(owner, str):
        try:
            return int(owner) == int(getattr(view, "viewer_id"))
        except (AttributeError, TypeError, ValueError):
            pass
    faction = _owner_faction(view, owner) or str(owner)
    return faction.strip().lower() == str(view.view_faction).strip().lower()


def _native_uv_pairs(value: Any) -> list[tuple[int, int]]:
    """Normalise the native side-neighbour return into uv pairs, defensively."""
    if hasattr(value, "tolist"):
        try:
            value = value.tolist()
        except Exception:
            pass
    pair = _as_uv(value)
    if pair is not None:
        return [(pair[0], pair[1])]
    pairs: list[tuple[int, int]] = []
    if isinstance(value, dict):
        for key in value:
            pairs.extend(_native_uv_pairs(key))
    elif isinstance(value, (list, tuple, set)):
        for item in value:
            pairs.extend(_native_uv_pairs(item))
    return pairs


def _uvt_neighbour(
    backend: Any, uvt: tuple[int, int, int], origin: tuple[int, int]
) -> tuple[int, int] | None:
    """Resolve the hex on the other side of a native uvt side when available."""
    hexmap = getattr(backend, "hexmap", None)
    for owner in (hexmap, backend):
        fn = getattr(owner, "uvt_to_neighbours", None)
        if not callable(fn):
            continue
        try:
            pairs = _native_uv_pairs(fn(tuple(uvt)))
        except Exception:
            continue
        candidates = [uv for uv in pairs if uv != origin]
        if candidates:
            candidates.sort(
                key=lambda uv: (abs(uv[0] - origin[0]) + abs(uv[1] - origin[1]), uv)
            )
            return candidates[0]
    return None


def _river_kind_name(value: Any) -> str | None:
    if value is None or value is False:
        return None
    try:
        number = int(value)
    except (TypeError, ValueError):
        return str(value)
    if number == 0:
        return None
    return _RIVER_KIND_NAMES.get(number, str(number))


def _collect_transport(view: Any) -> dict[str, Any]:
    """Read native road/rail/river edge data without inventing network rules.

    The public GameProxy exposes traffic only indirectly, so the actual
    Game/VectorMap backend is used when available.  Bool methods and the
    side-index traffic helper are all native predicates.  Direction indices
    are kept as native uvt values; the neighbour hex is added through the
    native HexMap helper when it is callable.
    """
    terrain = _full_terrain_data(view)
    terrain_keys: set[tuple[int, int]] = set()
    for key in terrain:
        uv = _as_uv(key)
        if uv is not None:
            terrain_keys.add((uv[0], uv[1]))
    backend = _native_map_backend(view)
    road_fn = getattr(backend, "is_road_between", None) if backend is not None else None
    rail_fn = getattr(backend, "is_rail_between", None) if backend is not None else None
    traffic_fn = getattr(backend, "get_traffic_between", None) if backend is not None else None
    river_fn = getattr(backend, "river_type_between", None) if backend is not None else None
    river_bool_fn = getattr(backend, "is_river_between", None) if backend is not None else None
    road_probed = rail_probed = river_probed = False
    road_records: dict[Any, dict[str, Any]] = {}
    rail_records: dict[Any, dict[str, Any]] = {}
    river_records: dict[Any, dict[str, Any]] = {}
    if backend is not None and any(
        callable(fn) for fn in (road_fn, rail_fn, traffic_fn, river_fn, river_bool_fn)
    ):
        # Native direction indices are 0..5 on current maps.  Probing 0..6
        # also accommodates a possible 1-based variant; invalid sides raise
        # and are simply skipped without making any availability claim.
        for origin in sorted(terrain_keys):
            for direction in range(7):
                uvt = (origin[0], origin[1], direction)
                road = rail = False
                traffic_value: int | None = None
                if callable(traffic_fn):
                    try:
                        traffic_value = int(traffic_fn(uvt))
                    except Exception:
                        traffic_value = None
                if callable(rail_fn):
                    try:
                        rail = bool(rail_fn(uvt))
                        rail_probed = True
                    except Exception:
                        pass
                elif traffic_value == 1:
                    rail = True
                    rail_probed = True
                if callable(road_fn):
                    try:
                        road = bool(road_fn(uvt))
                        road_probed = True
                    except Exception:
                        pass
                elif traffic_value is not None and traffic_value > 1:
                    road = True
                    road_probed = True
                river_kind: str | None = None
                if callable(river_fn):
                    try:
                        river_kind = _river_kind_name(river_fn(uvt))
                        river_probed = True
                    except Exception:
                        pass
                elif callable(river_bool_fn):
                    try:
                        river_kind = "river" if bool(river_bool_fn(uvt)) else None
                        river_probed = True
                    except Exception:
                        pass
                if not (road or rail or river_kind):
                    continue
                neighbour = _uvt_neighbour(backend, uvt, origin)
                record: dict[str, Any] = {
                    "from": [origin[0], origin[1]],
                    "to": [neighbour[0], neighbour[1]] if neighbour is not None else None,
                    "direction": direction,
                    "uvt": [origin[0], origin[1], direction],
                }
                key: Any = (
                    tuple(sorted((origin, neighbour)))
                    if neighbour is not None
                    else ("single", uvt)
                )
                if road and key not in road_records:
                    road_records[key] = record
                if rail and key not in rail_records:
                    rail_records[key] = record
                if river_kind and key not in river_records:
                    river_records[key] = {**record, "kind": river_kind}
    bridge_probed = False
    try:
        bridge_raw = list(view.get_functional_bridges_uvts() or [])
        bridge_probed = True
    except Exception:
        bridge_raw = []
    bridges: list[dict[str, Any]] = []
    for raw in bridge_raw:
        try:
            uvt = (int(raw[0]), int(raw[1]), int(raw[2]))
        except (TypeError, ValueError, IndexError):
            continue
        neighbour = _uvt_neighbour(backend, uvt, (uvt[0], uvt[1])) if backend is not None else None
        bridges.append(
            {
                "from": [uvt[0], uvt[1]],
                "to": [neighbour[0], neighbour[1]] if neighbour is not None else None,
                "direction": uvt[2],
                "uvt": list(uvt),
            }
        )
    return {
        "roads": list(road_records.values()),
        "rail": list(rail_records.values()),
        "rivers": list(river_records.values()),
        "functional_bridges": bridges,
        "available": {
            "roads": bool(road_probed),
            "rail": bool(rail_probed),
            "rivers": bool(river_probed),
            "bridges": bridge_probed,
        },
    }


def _situation_unit(
    app: Any, view: Any, unit: Any, *, side: str
) -> dict[str, Any]:
    # Reuse the full native unit detail/specialist mapping; counters in the UI
    # expose far more than strength pips, and the integrated view should not
    # silently drop those states.
    item = dict(_unit_summary(app, view, unit, detail=True))
    item["side"] = side
    item["low_strength"] = bool(
        item["steps_max"] > 0 and item["steps"] * 5 <= item["steps_max"] * 2
    )
    flags: list[str] = []
    if int(item.get("steps_suppressed") or 0) > 0:
        flags.append("suppressed")
    if not bool(item.get("in_supply", True)):
        flags.append("out_of_supply")
    if item["low_strength"]:
        flags.append("low_strength")
    if _fort_active(item.get("entrenchment")):
        flags.append("entrenched")
    if bool(item.get("weak")):
        flags.append("weak")
    if not bool(item.get("in_hq_range", True)):
        flags.append("outside_hq_range")
    if bool(item.get("over_supply")):
        flags.append("oversupply")
    if bool(item.get("supply_dump")):
        flags.append("supply_dump")
    if any(bool(spec.get("active")) for spec in item.get("specialists") or []):
        flags.append("specialists_active")
    try:
        if not bool(item.get("actionable")) and side == "friendly":
            flags.append("no_actions_remaining")
    except Exception:
        pass
    item["status_flags"] = flags
    return item


def _public_intel_markers(raw_markers: Any) -> list[Any]:
    """Keep only what the player-facing intel marker shows.

    The native view's marker objects also carry ``hq_id``.  That affiliation
    is not part of the marker drawn on the map and could identify an enemy HQ
    relation not otherwise readable from the same seat.  Drop it from every
    live output; post-game history is a separate, explicitly full-reveal API.
    """
    try:
        items = list(raw_markers or [])
    except Exception:
        return []
    public: list[Any] = []
    for item in items:
        if isinstance(item, (list, tuple)):
            uv = _as_uv(item)
            if uv is not None:
                public.append(uv)
            continue
        if isinstance(item, dict):
            source = item

            def field(name: str) -> Any:
                return source.get(name)

        else:
            def field(name: str) -> Any:
                try:
                    return getattr(item, name, None)
                except Exception:
                    return None

        uv = _as_uv(field("uv"))
        if uv is None:
            continue
        marker: dict[str, Any] = {"uv": uv}
        for name in ("nationality", "faction", "desc_unit_type", "weak"):
            value = field(name)
            if value is not None:
                marker[name] = _jsonable(value)
        # This flag is public in the manual but was called "weak"; retain the
        # native field name and raw value for compatibility.
        public.append(marker)
    return public


def _public_visible_stragglers(view: Any) -> list[dict[str, Any]]:
    """Serialize the seat-visible straggler billboards, not the hidden map."""
    fn = getattr(view, "get_visible_stragglers", None)
    if not callable(fn):
        return []
    records: list[dict[str, Any]] = []
    for item in fn() or []:
        uv = _as_uv(getattr(item, "uv", None))
        if uv is None:
            continue
        blocks: Any = getattr(item, "blocks_movements", None)
        if callable(blocks):
            try:
                blocks = blocks()
            except Exception:
                blocks = None
        if blocks is None:
            blocks = getattr(item, "block_movement", None)
        records.append(
            {
                "uv": uv,
                "faction": str(getattr(item, "faction", "") or ""),
                "steps": _jsonable(getattr(item, "st", None)),
                "nationality": _jsonable(getattr(item, "nationality", None)),
                "equipment": _jsonable(getattr(item, "equipment", None)),
                "blocks_movements": bool(blocks) if blocks is not None else None,
            }
        )
    records.sort(
        key=lambda entry: (
            entry["uv"][1],
            entry["uv"][0],
            entry["faction"],
            str(entry.get("nationality") or ""),
        )
    )
    return records


def _collect_visible_facilities(app: Any, view: Any) -> tuple[dict[str, Any], dict[tuple[int, int], str]]:
    """Gather the same visible map facilities as uoc2_get_extra_info(map)."""
    result: dict[str, Any] = {
        "supply_hubs": [],
        "supply_sources": [],
        "enemy_supply_sources": [],
        "airports": None,
        "intel_markers": [],
        "out_of_supply_hubs": None,
        "errors": {},
    }
    marks: dict[tuple[int, int], str] = {}

    def mark(raw: Any, symbol: str) -> None:
        for uv in sorted(_collect_uvs(raw)):
            marks.setdefault(uv, symbol)

    calls = (
        ("supply_hubs", lambda: list(view.get_visible_supply_hubs() or [])),
        ("supply_sources", lambda: list(view.get_visible_supply_sources(view.phase) or [])),
        ("airports", lambda: view.get_airports_data()),
        ("intel_markers", lambda: view.get_intel_markers(False)),
        ("out_of_supply_hubs", lambda: view.get_ct_supply_hubs_out_of_supply()),
    )
    for key, fn in calls:
        try:
            raw = fn()
        except Exception as exc:
            result["errors"][key] = f"{type(exc).__name__}: {exc}"
            continue
        if key in {"supply_hubs", "supply_sources"}:
            result[key] = [_facility_record(app, item) for item in (raw or [])]
        elif key == "intel_markers":
            result[key] = _public_intel_markers(raw)
        else:
            result[key] = _jsonable(raw)
        if key == "supply_hubs":
            mark(raw, "H")
        elif key == "supply_sources":
            mark(raw, "S")
        elif key == "airports":
            mark(result[key], "A")
        elif key == "intel_markers":
            mark(raw, "I")
    # The opponent's public supply sources are returned by a separate native
    # view method.  Absence on small test doubles is not an error; keep the
    # key and only record a real call failure.
    enemy_source_fn = getattr(view, "get_enemy_visible_supply_sources", None)
    if callable(enemy_source_fn):
        try:
            enemy_sources = list(enemy_source_fn() or [])
        except Exception as exc:
            result["errors"]["enemy_supply_sources"] = f"{type(exc).__name__}: {exc}"
        else:
            result["enemy_supply_sources"] = [
                _facility_record(app, item) for item in enemy_sources
            ]
            mark(enemy_sources, "S")
    return result, marks


def _situation_hq(app: Any, view: Any, hq: Any) -> dict[str, Any]:
    try:
        return _hq_summary(app, view, hq)
    except Exception:
        return _hq_observation(app, hq, own=True)


def _viewer_fow_predicate(view: Any) -> Any | None:
    """Return the seat-cropped native fog predicate (truthy = obscured)."""
    method = getattr(view, "get_viewer_fow_method", None)
    if not callable(method):
        return None
    try:
        predicate = method()
    except Exception:
        return None
    return predicate if callable(predicate) else None


def _movement_data_flag(data: Any, name: str, index: int) -> bool:
    value = getattr(data, name, None)
    if value is None and isinstance(data, (list, tuple)) and len(data) > index:
        value = data[index]
    return bool(value)


def _scope_supply_overlay(payload: dict[str, Any], in_area: Any) -> dict[str, Any]:
    """Crop every coordinate-bearing supply-overlay list to the requested bbox."""
    scoped: dict[str, Any] = {}
    for key, value in payload.items():
        if not isinstance(value, list):
            scoped[key] = value
            continue
        kept: list[Any] = []
        for item in value:
            if isinstance(item, dict) and "uv" in item:
                uv = _as_uv(item.get("uv"))
                if uv is not None and in_area((uv[0], uv[1])):
                    kept.append(item)
            elif (
                isinstance(item, (list, tuple))
                and len(item) >= 2
                and all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in item[:2])
            ):
                if in_area((int(item[0]), int(item[1]))):
                    kept.append(item)
            elif any(in_area(uv) for uv in _collect_uvs(item)):
                kept.append(item)
            # Scalar-only metadata is not a per-hex entry; keep it unchanged.
            elif not _collect_uvs(item) and not (
                isinstance(item, (list, tuple)) and len(item) >= 2
            ):
                kept.append(item)
        scoped[key] = kept
    return scoped


def _situation_from_view(
    app: Any,
    view: Any,
    bbox: list[int] | None = None,
    overlays: Any = None,
) -> dict[str, Any]:
    """Build a seat-filtered, text-native battlefield picture.

    Three aligned character layers separate terrain, political control and
    visible actors. Structured notable_hexes carry the values a human reads
    from unit counters. Only get_visible_* data from the fixed-seat proxy is
    used; enemy entries are precisely the currently spotted units/HQs.
    """
    requested_overlays = _normalise_situation_overlays(overlays)
    area: tuple[int, int, int, int] | None = None
    if bbox is not None:
        if not isinstance(bbox, (list, tuple)) or len(bbox) != 4:
            raise DomainError("invalid_argument", "bbox must be [u_min, v_min, u_max, v_max].")
        area = tuple(int(value) for value in bbox)
        if area[0] > area[2] or area[1] > area[3]:
            raise DomainError("invalid_argument", "bbox minimums must not exceed maximums.")
    terrain: dict[tuple[int, int], Any] = {}
    for key, data in _full_terrain_data(view).items():
        uv = _as_uv(key)
        if uv is not None:
            terrain[(uv[0], uv[1])] = data
    if area is None:
        if not terrain:
            area = (0, -1, 0, -1)
        else:
            area = (
                min(uv[0] for uv in terrain),
                min(uv[1] for uv in terrain),
                max(uv[0] for uv in terrain),
                max(uv[1] for uv in terrain),
            )
    u_min, v_min, u_max, v_max = area
    own = str(view.view_faction)

    def in_area(uv: tuple[int, int]) -> bool:
        return u_min <= uv[0] <= u_max and v_min <= uv[1] <= v_max

    all_units = [
        unit for unit in (view.get_visible_units() or [])
        if not bool(getattr(unit, "kia", False))
    ]
    friendly = [unit for unit in all_units if str(unit.faction) == own]
    enemies = [unit for unit in all_units if str(unit.faction) != own]
    try:
        all_hqs = list(view.get_visible_hqs() or [])
    except Exception:
        all_hqs = []
    friendly_hqs = [hq for hq in all_hqs if str(hq.faction) == own]
    enemy_hqs = [hq for hq in all_hqs if str(hq.faction) != own]
    try:
        objectives = list(view.get_visible_objectives() or [])
    except Exception:
        objectives = []
    try:
        weather_raw = dict(view.get_weather_data() or {})
    except Exception:
        weather_raw = {}
    weather: dict[tuple[int, int], str] = {}
    for key, value in weather_raw.items():
        uv = _as_uv(key)
        if uv is not None:
            weather[(uv[0], uv[1])] = str(value)
    facilities, facility_marks = _collect_visible_facilities(app, view)
    fow_predicate = _viewer_fow_predicate(view)
    visibility_available = fow_predicate is not None
    intel_uvs = _collect_uvs(facilities.get("intel_markers", []))
    movement_for_visibility: dict[Any, Any] = {}
    if visibility_available:
        try:
            movement_for_visibility = dict(view.get_movement_view_data() or {})
        except Exception:
            movement_for_visibility = {}
    try:
        all_visible_stragglers = _public_visible_stragglers(view)
        stragglers = [
            item for item in all_visible_stragglers
            if in_area((int(item["uv"][0]), int(item["uv"][1])))
        ]
        straggler_error = None
    except Exception as exc:
        all_visible_stragglers = []
        stragglers = []
        straggler_error = f"{type(exc).__name__}: {exc}"

    def scope_facilities(raw_facilities: dict[str, Any]) -> dict[str, Any]:
        """Every per-hex facility payload honours the same requested bbox."""
        scoped = dict(raw_facilities)
        for key in ("supply_hubs", "supply_sources", "enemy_supply_sources", "intel_markers"):
            scoped[key] = [
                item
                for item in (raw_facilities.get(key) or [])
                if any(in_area(uv) for uv in _collect_uvs(item))
            ]
        airport_raw = raw_facilities.get("airports")
        if isinstance(airport_raw, dict):
            scoped_airports = dict(airport_raw)
            for key, value in airport_raw.items():
                if isinstance(value, list) and any(
                    _collect_uvs(item) for item in value if isinstance(item, (dict, list, tuple))
                ):
                    scoped_airports[key] = [
                        item
                        for item in value
                        if any(in_area(uv) for uv in _collect_uvs(item))
                    ]
            scoped["airports"] = scoped_airports
        elif isinstance(airport_raw, list):
            scoped["airports"] = [
                item
                for item in airport_raw
                if any(in_area(uv) for uv in _collect_uvs(item))
            ]
        if isinstance(raw_facilities.get("out_of_supply_hubs"), list):
            hub_ids_in_area = {str(item.get("id")) for item in scoped.get("supply_hubs") or [] if isinstance(item, dict)}
            scoped["out_of_supply_hubs"] = [
                item for item in raw_facilities["out_of_supply_hubs"]
                if str(item.get("id") if isinstance(item, dict) else item) in hub_ids_in_area
            ]
        return scoped

    facilities = scope_facilities(facilities)
    ui_messages = _native_ui_messages(app)
    fort_records: list[dict[str, Any]] = []
    for uv in sorted(terrain, key=lambda item: (item[1], item[0])):
        if not in_area(uv):
            continue
        value = getattr(terrain[uv], "fort", None)
        if _fort_active(value):
            fort_records.append({"uv": [uv[0], uv[1]], "fort": _jsonable(value)})
    weather_records = [
        {"uv": [uv[0], uv[1]], "weather": value}
        for uv, value in sorted(weather.items(), key=lambda item: (item[0][1], item[0][0]))
        if in_area(uv)
    ]

    def group_by_uv(items: list[Any]) -> dict[tuple[int, int], list[Any]]:
        grouped: dict[tuple[int, int], list[Any]] = {}
        for item in items:
            uv = _as_uv(getattr(item, "uv", None))
            if uv is not None and in_area((uv[0], uv[1])):
                grouped.setdefault((uv[0], uv[1]), []).append(item)
        return grouped

    units_friendly, units_enemy = group_by_uv(friendly), group_by_uv(enemies)
    hqs_friendly, hqs_enemy = group_by_uv(friendly_hqs), group_by_uv(enemy_hqs)
    objectives_at = group_by_uv(objectives)
    transport_all = _collect_transport(view)

    def edge_in_scope(edge: dict[str, Any]) -> bool:
        for field in ("from", "to"):
            value = edge.get(field)
            if value is not None and in_area((int(value[0]), int(value[1]))):
                return True
        return False

    transport: dict[str, list[dict[str, Any]]] = {}
    touched: dict[str, set[tuple[int, int]]] = {}
    for network in ("roads", "rail", "rivers", "functional_bridges"):
        scoped = [edge for edge in transport_all[network] if edge_in_scope(edge)]
        transport[network] = scoped
        hexes: set[tuple[int, int]] = set()
        for edge in scoped:
            for field in ("from", "to"):
                value = edge.get(field)
                if value is not None:
                    hexes.add((int(value[0]), int(value[1])))
        touched[network] = hexes

    rows: list[dict[str, Any]] = []
    notable_keys: set[tuple[int, int]] = set()
    visible_tile_count = 0

    def visibility_state(uv: tuple[int, int]) -> str:
        if not visibility_available:
            return " "
        try:
            hidden = bool(fow_predicate(uv))
        except Exception:
            # Fail closed on a probe error: never imply that an unreadable
            # tile is currently visible.
            return "?"
        if not hidden:
            return "V"
        if uv in intel_uvs:
            return "I"
        movement_cell = movement_for_visibility.get(uv)
        if movement_cell is not None and _movement_data_flag(movement_cell, "is_empty", 2):
            return "K"
        return "?"

    for v in range(v_min, v_max + 1):
        terrain_chars: list[str] = []
        control_chars: list[str] = []
        force_chars: list[str] = []
        visibility_chars: list[str] = []
        road_chars: list[str] = []
        rail_chars: list[str] = []
        river_chars: list[str] = []
        bridge_chars: list[str] = []
        fort_chars: list[str] = []
        weather_chars: list[str] = []
        facility_chars: list[str] = []
        for u in range(u_min, u_max + 1):
            uv = (u, v)
            data = terrain.get(uv)
            if data is None:
                terrain_chars.append(" ")
                control_chars.append(" ")
                force_chars.append(" ")
                visibility_chars.append(" ")
                road_chars.append(" ")
                rail_chars.append(" ")
                river_chars.append(" ")
                bridge_chars.append(" ")
                fort_chars.append(" ")
                weather_chars.append(" ")
                facility_chars.append(" ")
                continue
            visible_tile_count += 1
            terrain_chars.append(_terrain_symbol(getattr(data, "terrain_name", "")))
            visibility_chars.append(visibility_state(uv))
            try:
                owner_raw = view.get_uv_owner(uv)
                owner = _owner_faction(view, owner_raw) or ""
            except Exception:
                owner = ""
            if not owner:
                control_chars.append(".")
            elif owner.strip().lower() == own.strip().lower():
                control_chars.append("+")
            else:
                control_chars.append("-")
            has_own = bool(units_friendly.get(uv) or hqs_friendly.get(uv))
            has_enemy = bool(units_enemy.get(uv) or hqs_enemy.get(uv))
            if has_own and has_enemy:
                force_chars.append("!")
            elif has_own:
                force_chars.append("F")
            elif has_enemy:
                force_chars.append("E")
            elif objectives_at.get(uv):
                force_chars.append("*")
            else:
                force_chars.append(".")
            if has_own or has_enemy or objectives_at.get(uv):
                notable_keys.add(uv)
            road_chars.append("=" if uv in touched["roads"] else ".")
            rail_chars.append("R" if uv in touched["rail"] else ".")
            river_chars.append("~" if uv in touched["rivers"] else ".")
            bridge_chars.append("B" if uv in touched["functional_bridges"] else ".")
            fort_chars.append(_fort_symbol(getattr(data, "fort", None)))
            weather_chars.append(_weather_symbol(weather.get(uv)))
            facility_chars.append(facility_marks.get(uv, "."))
        row = {
                "v": v,
                "terrain": "".join(terrain_chars),
                "control": "".join(control_chars),
                "forces": "".join(force_chars),
                "visibility": "".join(visibility_chars),
                "roads": "".join(road_chars),
                "rail": "".join(rail_chars),
                "rivers": "".join(river_chars),
                "bridges": "".join(bridge_chars),
                "forts": "".join(fort_chars),
                "weather": "".join(weather_chars),
                "facilities": "".join(facility_chars),
            }
        if not visibility_available:
            del row["visibility"]
        rows.append(row)

    notable_hexes: list[dict[str, Any]] = []
    for uv in sorted(notable_keys, key=lambda item: (item[1], item[0])):
        data = terrain[uv]
        entry: dict[str, Any] = {
            "uv": [uv[0], uv[1]],
            "terrain": str(getattr(data, "terrain_name", "") or ""),
            "terrain_symbol": _terrain_symbol(getattr(data, "terrain_name", "")),
        }
        if visibility_available:
            entry["visibility"] = visibility_state(uv)
        try:
            owner_raw = view.get_uv_owner(uv)
            owner_value = _jsonable(owner_raw)
        except Exception:
            owner_raw = None
            owner_value = None
        entry["owner"] = owner_value
        owner_faction = _owner_faction(view, owner_raw)
        if owner_faction is not None:
            entry["owner_faction"] = owner_faction
        fort = getattr(data, "fort", None)
        if fort is not None and fort not in (0, False, ""):
            entry["fort"] = _jsonable(fort)
        if uv in weather:
            entry["weather"] = weather[uv]
        own_u = units_friendly.get(uv, [])
        enemy_u = units_enemy.get(uv, [])
        own_h = hqs_friendly.get(uv, [])
        enemy_h = hqs_enemy.get(uv, [])
        if own_u:
            entry["friendly_units"] = [
                _situation_unit(app, view, unit, side="friendly") for unit in own_u
            ]
        if enemy_u:
            entry["visible_enemy_units"] = [
                _situation_unit(app, view, unit, side="visible_enemy") for unit in enemy_u
            ]
        if own_h:
            entry["friendly_hqs"] = [
                _situation_hq(app, view, hq) for hq in own_h
            ]
        if enemy_h:
            entry["visible_enemy_hqs"] = [
                _hq_observation(app, hq, own=False) for hq in enemy_h
            ]
        if objectives_at.get(uv):
            entry["objectives"] = [
                _objective_summary(app, objective, controlled_by=owner_faction)
                for objective in objectives_at[uv]
            ]
        notable_hexes.append(entry)

    out_of_supply = sorted(
        int(unit.id) for unit in friendly
        if not bool(getattr(unit, "in_supply_standard", True))
    )
    low_strength = [
        {"id": int(unit.id), "steps": int(getattr(unit, "act_st", 0) or 0),
         "steps_max": int(getattr(unit, "max_st", 0) or 0), "strength": _strength_breakdown(unit)}
        for unit in friendly
        if int(getattr(unit, "max_st", 0) or 0) > 0
        and int(getattr(unit, "act_st", 0) or 0) * 5 <= int(getattr(unit, "max_st", 0) or 0) * 2
    ]
    topbar = None
    try:
        topbar = _topbar_info(view)
    except Exception:
        pass
    overlay_payload: dict[str, Any] = {"requested": requested_overlays}
    if requested_overlays:
        overlay_errors: dict[str, str] = {}
        for overlay_name in requested_overlays:
            try:
                if overlay_name == "movement":
                    movement_payload = _movement_overlay(view)
                    movement_cells = [
                        cell for cell in movement_payload["cells"]
                        if in_area((int(cell["uv"][0]), int(cell["uv"][1])))
                    ]
                    movement_payload["cells"] = movement_cells
                    movement_payload["zoc_uvs"] = [cell["uv"] for cell in movement_cells if cell["zoc"]]
                    movement_payload["min_3_uvs"] = [cell["uv"] for cell in movement_cells if cell["min_3"]]
                    movement_payload["known_empty_uvs"] = [cell["uv"] for cell in movement_cells if cell["is_empty"]]
                    overlay_payload["movement"] = movement_payload
                elif overlay_name == "supply":
                    overlay_payload["own_supply_view"] = _scope_supply_overlay(
                        _normalise_supply_overlay(view.get_supply_values(True)), in_area
                    )
                    overlay_payload["enemy_supply_view"] = _scope_supply_overlay(
                        _normalise_supply_overlay(view.get_supply_values(False)), in_area
                    )
            except Exception as exc:
                overlay_errors[overlay_name] = f"{type(exc).__name__}: {exc}"
        if overlay_errors:
            overlay_payload["errors"] = overlay_errors
        overlay_payload["scope"] = {
            "bbox": [u_min, v_min, u_max, v_max] if terrain else None,
            "only_in_scope": True,
        }
    return {
        "read_only": True,
        "seat": own,
        "revision": _revision(view),
        "turn": int(view.turn),
        "date": str(view.get_turn_date()),
        "scenario": str(view.get_scenario_tag()),
        "scope": {
            "bbox": [u_min, v_min, u_max, v_max] if terrain else None,
            "u_range": [u_min, u_max] if terrain else [],
            "v_range": [v_min, v_max] if terrain else [],
            "rows": len(rows),
            "hexes": visible_tile_count,
            "per_hex_data_scoped": True,
            "global_fields": ["totals", "alerts", "ui_messages", "topbar"],
        },
        "map_layers": rows,
        "visibility_available": visibility_available,
        "transport": {
            "available": transport_all["available"],
            "counts": {
                "roads": len(transport["roads"]),
                "rail": len(transport["rail"]),
                "rivers": len(transport["rivers"]),
                "functional_bridges": len(transport["functional_bridges"]),
            },
            "roads": transport["roads"],
            "rail": transport["rail"],
            "rivers": transport["rivers"],
            "functional_bridges": transport["functional_bridges"],
            "edge_format": (
                "Each edge has from=[u,v], to=[neighbour_u,neighbour_v] when the native "
                "HexMap helper could resolve it (else null), direction=native uvt[2], "
                "and uvt=[u,v,direction]. River edges also carry kind. The presence "
                "layers mark every in-scope hex touched by at least one such edge."
            ),
        },
        "notable_hexes": notable_hexes,
        "forts": fort_records,
        "weather": weather_records,
        "facilities": facilities,
        "stragglers": stragglers,
        "straggler_count": len(stragglers),
        "straggler_error": straggler_error,
        "ui_messages": ui_messages,
        "overlays": overlay_payload,
        "totals": {
            "friendly_units": len(friendly),
            "visible_enemy_units": len(enemies),
            "friendly_hqs": len(friendly_hqs),
            "visible_enemy_hqs": len(enemy_hqs),
            "visible_objectives": len(objectives),
            "visible_stragglers": len(all_visible_stragglers),
        },
        "alerts": {
            "own_out_of_supply_unit_ids": out_of_supply,
            "supply_losses": list(_supply_losses(app, view, {int(u.id) for u in friendly}).values()),
            "own_low_strength_units": low_strength,
        },
        "topbar": topbar,
        "legend": {
            "row_format": (
                "Each row string has one character per u in scope.u_range[0]..scope.u_range[1] "
                "(left to right); v is the row coordinate."
            ),
            "terrain": _SITUATION_TERRAIN_CODES,
            "control": {
                "+": "controlled by your faction",
                "-": "controlled by another faction",
                ".": "neutral or no owner reported",
                " ": "no map tile in terrain data",
            },
            "forces": {
                "F": "your unit(s) and/or HQ present",
                "E": "currently visible enemy unit(s) and/or HQ present",
                "!": "both sides present in this hex",
                "*": "visible objective, no visible unit/HQ in the hex",
                ".": "no visible unit, HQ or objective marker",
                " ": "no map tile in terrain data",
            },
            "visibility": {
                "available": visibility_available,
                "V": "currently visible to this seat (fog predicate is false)",
                "?": "obscured by fog or not currently observable; absence of a contact is not evidence of an empty hex",
                "K": "not currently visible, but the native Movement View marks this as known empty of enemy units",
                "I": "not currently visible; a seat-visible intel marker is present (public marker fields only)",
                " ": "no map tile in terrain data",
                "note": "This layer comes from the native viewer-scoped fog predicate, not from control, spotted units or guessed knowledge.",
            },
            "transport": {
                "roads": {"=": "at least one native road side touches this hex", ".": "no road"},
                "rail": {"R": "at least one native rail side touches this hex", ".": "no rail"},
                "rivers": {"~": "at least one native river/ridge/escarpment side touches this hex", ".": "no river-like side"},
                "bridges": {"B": "functional bridge side touches this hex", ".": "no functional bridge at this hex"},
                "edge_details": "Use transport.roads/rail/rivers/functional_bridges for from/to/direction/kind; layers are incidence markers, not the exact side geometry.",
            },
            "forts": {
                "1": "native fortification level 1 touches this hex",
                "2": "native fortification level 2 touches this hex",
                "F": "intact fortified position",
                "x": "destroyed fortification (raw state is 'destroyed')",
                ".": "no fort reported on this hex",
                " ": "no map tile in terrain data",
            },
            "weather": {
                "M": "mud", "S": "snow", "R": "rain", "!": "storm",
                "F": "fog", "D": "dust", "H": "heat",
                ".": "dry/clear (or no weather listed by native get_weather_data)",
                " ": "no map tile in terrain data",
                "other letter": "first letter of another native weather name; raw names are in weather[]",
            },
            "facilities": {
                "H": "visible supply hub", "S": "visible supply source",
                "A": "airport-related coordinate", "I": "intel marker",
                ".": "no visible facility marker from these sources",
                " ": "no map tile in terrain data",
                "note": "One character cannot show overlapping facility kinds; facilities{} has the complete lists by kind.",
            },
        },
        "notes": [
            "Uses only the fixed-seat visibility proxy; E marks currently spotted enemy entities, never hidden ones.",
            "visibility is a separate viewer-fog layer: V=currently visible, ?=obscured, K=known empty from Movement View, I=public intel marker. A missing E is not proof that an obscured hex is empty.",
            "Terrain symbols are derived from native terrain_name codes (CTY, CDES ruins, SWP/FSWP, and others); intact forts use F and destroyed forts use x. Raw values remain in forts[]/weather[] and rich map tiles.",
            "Road, rail and river sides plus functional bridges come from native map predicates/uvt data. Presence layers show which hexes they touch; transport edge lists give exact endpoints/directions and river kind. Map artwork and unrelated UI icons are not reproduced.",
            "facilities{} mirrors visible friendly/enemy public supply sources, supply hubs, airports and out-of-supply hubs plus sanitized intel markers (no hq_id); per-kind errors do not abort the view. stragglers[] is the native visible billboard list.",
            "A bbox crops all per-hex layers, facilities, stragglers, transport edges touching it and requested overlay tables. totals/alerts/topbar/ui_messages remain explicitly global.",
            "ui_messages reads the native MessageCtrl list currently displayed; it is not a persistent log of dismissed messages. Optional overlays movement/supply add full tables only when requested (cropped to bbox).",
        ],
    }


def get_situation(
    app: Any,
    seat: str,
    bbox: list[int] | None = None,
    overlays: Any = None,
    *,
    delta: bool = False,
    since_view_token: str | None = None,
) -> dict[str, Any]:
    """Read-only integrated view; optional explicit delta against a state-scoped baseline."""
    _ctrl, view = _require_agent_turn(app, seat, allow_finished=True)
    status = get_status(app, seat)
    result = _situation_from_view(app, view, bbox, overlays)
    result.update(
        {
            "phase": status["phase"],
            "can_act": bool(status["can_act"]),
            "finished": bool(status.get("finished")),
        }
    )
    # Token, diff and stored baseline all use this undecorated private copy.
    # Response metadata is presentation only and can never become baseline data.
    snapshot = copy.deepcopy(result)
    token = _situation_token(view, seat, snapshot)
    requested = bool(delta)
    base_entry: dict[str, Any] | None = None
    invalid_reason: str | None = None
    if requested:
        if since_view_token is not None:
            wanted = str(since_view_token)
            base_entry = _SITUATION_BASELINES.get(wanted)
            if base_entry is None:
                invalid_reason = (
                    "baseline_expired" if wanted in _SITUATION_EXPIRED else "baseline_not_found"
                )
        else:
            base_entry = _latest_situation_baseline(view, seat, result)
            if base_entry is None:
                invalid_reason = "no_baseline"
        if base_entry is not None:
            current_context = _situation_context(view, seat, result)
            if any(
                base_entry.get(key) != current_context[key]
                for key in ("game", "seat", "scenario")
            ):
                invalid_reason = "baseline_context_changed"
            elif base_entry.get("scope") != current_context["scope"]:
                invalid_reason = "scope_changed"
            else:
                previous_rev = _revision_triplet(base_entry.get("revision"))
                current_rev = _revision_triplet(current_context["revision"])
                if previous_rev is None or current_rev is None:
                    invalid_reason = "baseline_revision_unreadable"
                elif current_rev < previous_rev:
                    invalid_reason = "state_rewound_rebuild"
    if requested and base_entry is not None and invalid_reason is None:
        changes = _diff_situation(base_entry["result"], snapshot)
        response = _situation_delta_response(
            snapshot, base_entry=base_entry, token=token, changes=changes
        )
        _remember_situation_baseline(view, seat, snapshot, token)
        return response

    full = copy.deepcopy(snapshot)
    full["view_token"] = token
    full["view_cache"] = {
        "format": "uoc2.situation.v2",
        "state_scoped": True,
        "snapshot_addressed": True,
        "immutable_baselines": True,
        "baseline_slots": _SITUATION_BASELINE_LIMIT,
        "delta_hint": (
            "Call get_situation again with delta=true and since_view_token=<view_token>, "
            "keeping bbox, overlays, seat and game unchanged. A missing/expired/rewound "
            "baseline automatically returns a full snapshot again. A changed snapshot "
            "(including transient ui_messages) gets a different token, even at the same revision."
        ),
    }
    if requested:
        full["delta"] = {
            "requested": True,
            "applied": False,
            "full_returned": True,
            "reason": invalid_reason or "baseline_invalid",
            "base_view_token": str(since_view_token) if since_view_token is not None else None,
            "current_view_token": token,
        }
    _remember_situation_baseline(view, seat, snapshot, token)
    return full


def _info_call(fn: Any, *, materialize: bool = False) -> tuple[Any, str | None]:
    try:
        value = fn()
        if materialize and value is not None:
            value = list(value)
        return _jsonable(value), None
    except Exception as exc:
        return None, f"{type(exc).__name__}: {exc}"


def _clip_sequences(value: Any, limit: int = 160) -> Any:
    """Keep bulky native geometry useful without flooding the MCP response."""
    if isinstance(value, list):
        if len(value) <= limit:
            return [_clip_sequences(item, limit) for item in value]
        return {
            "returned": len(value),
            "truncated": True,
            "items": [_clip_sequences(item, limit) for item in value[:limit]],
        }
    if isinstance(value, dict):
        return {str(key): _clip_sequences(item, limit) for key, item in value.items()}
    return value


def _rivers_and_bridges_value(view: Any) -> Any:
    fn = getattr(view, "get_rivers_and_bridges")
    try:
        return fn()
    except TypeError:
        return fn(False)


def _uv_lists(positions: Any) -> list[list[int]]:
    return [list(position) for position in _position_tuples(positions)]


def _weather_overlay(view: Any) -> dict[str, Any]:
    """The game's per-hex weather overlay. Dry hexes are omitted natively."""
    raw = view.get_weather_data() or {}
    cells = [
        {"uv": [int(uv[0]), int(uv[1])], "weather": str(weather)}
        for uv, weather in sorted(
            raw.items(), key=lambda pair: (int(pair[0][1]), int(pair[0][0]))
        )
    ]
    return {
        "cells": cells,
        "dry_hexes_omitted": True,
        "note": "Uses the game's weather overlay data. A hex not listed here is dry.",
    }


def _movement_overlay(view: Any) -> dict[str, Any]:
    """Expose the same flags the human Movement View draws on each hex."""
    raw = view.get_movement_view_data() or {}
    cells: list[dict[str, Any]] = []

    def flag(data: Any, name: str, index: int) -> bool:
        value = getattr(data, name, None)
        if value is None and isinstance(data, (list, tuple)) and len(data) > index:
            value = data[index]
        return bool(value)

    for uv, data in sorted(
        raw.items(), key=lambda pair: (int(pair[0][1]), int(pair[0][0]))
    ):
        cells.append(
            {
                "uv": [int(uv[0]), int(uv[1])],
                "zoc": flag(data, "zoc", 0),
                "min_3": flag(data, "min_3", 1),
                "is_empty": flag(data, "is_empty", 2),
            }
        )
    return {
        "cells": cells,
        "zoc_uvs": [cell["uv"] for cell in cells if cell["zoc"]],
        "min_3_uvs": [cell["uv"] for cell in cells if cell["min_3"]],
        "known_empty_uvs": [cell["uv"] for cell in cells if cell["is_empty"]],
        "legend": {
            "zoc": "Zone of Control",
            "min_3": "movement-point penalty area",
            "is_empty": "known free of enemy units",
        },
    }


def _normalise_supply_overlay(raw: Any) -> dict[str, Any]:
    """Turn the game's per-hex supply view data into JSON arrays.

    Native keys are (u, v) tuples and its sets are not JSON.  Keep every native
    field but make coordinates explicit arrays, matching uoc2_get_map.
    """
    if not isinstance(raw, dict):
        return {"value": _jsonable(raw)}

    def uv_of(key: Any) -> list[int]:
        return [int(key[0]), int(key[1])]

    result: dict[str, Any] = {}
    for key, value in raw.items():
        if key in {"hex_icons", "uvs", "uvs_selected", "out_of_supply_units", "out_of_supply_hqs"}:
            entries = []
            for uv, item in (value or {}).items():
                entries.append({"uv": uv_of(uv), "value": _jsonable(item)})
            entries.sort(key=lambda entry: (entry["uv"][1], entry["uv"][0]))
            result[str(key)] = entries
        elif key in {"out_of_supply", "possible_hub_positions", "impossible_hub_positions"}:
            result[str(key)] = _uv_lists(value)
        elif key in {"supply_sources", "cities", "bridges"}:
            result[str(key)] = _jsonable(value)
        else:
            result[str(key)] = _jsonable(value)
    return result


def _topbar_info(view: Any) -> dict[str, Any]:
    """Values visible in the native top bar (theatre supply and trucks)."""
    result: dict[str, Any] = {
        "theater_supply_percent": _jsonable(view.get_supply_value()),
        "trucks_now_and_next_three_turns": _jsonable(
            list(view.get_available_trucks_list(view.phase) or [])
        ),
        "prestige": _jsonable(getattr(view, "prestige", None)),
        "turn": int(view.turn),
        "turn_limit": int(view.num_turns),
    }
    trucks = result["trucks_now_and_next_three_turns"]
    if isinstance(trucks, list) and trucks:
        result["trucks_now"] = trucks[0]
    result["truck_list_order"] = (
        "index 0 = now, index 1 = next turn, index 2 = in two turns, "
        "index 3 = in three turns (native gamebar labels)"
    )
    return result


def _extra_info_from_view(app: Any, view: Any, include: list[str] | None = None) -> dict[str, Any]:
    """Read-only information that is visible on the map/interface but is not a legal action.

    Subsets: map, overlays, logistics, topbar, rewards, hq_upgrades, history,
    debrief.  This view is read-only; executable versions of draftable actions live in the options
    returned by uoc2_get_unit_options / uoc2_get_hq_options /
    uoc2_get_strategic_options.
    """
    allowed = (
        "map",
        "overlays",
        "logistics",
        "topbar",
        "rewards",
        "hq_upgrades",
        "history",
        "debrief",
    )
    if include is None:
        chosen = list(allowed)
    else:
        if isinstance(include, str):
            include = [include]
        if not isinstance(include, (list, tuple)) or any(str(item) not in allowed for item in include):
            raise DomainError("invalid_argument", f"include must be a list drawn from {list(allowed)}.")
        chosen = []
        for item in include:
            if str(item) not in chosen:
                chosen.append(str(item))
    result: dict[str, Any] = {
        "revision": _revision(view),
        "turn": int(view.turn),
        "active_faction": str(view.phasing_faction),
        "included": chosen,
        "read_only": True,
    }
    errors: dict[str, str] = {}

    def keep(section: str, key: str, fn: Any, *, materialize: bool = False) -> None:
        value, error = _info_call(fn, materialize=materialize)
        if error:
            errors[f"{section}.{key}"] = error
        else:
            result.setdefault(section, {})[key] = value

    if "map" in chosen:
        keep("map", "visible_supply_hubs", lambda: list(view.get_visible_supply_hubs() or []))
        keep("map", "visible_supply_sources", lambda: list(view.get_visible_supply_sources(view.phase) or []))
        enemy_source_fn = getattr(view, "get_enemy_visible_supply_sources", None)
        if callable(enemy_source_fn):
            keep("map", "visible_enemy_supply_sources", lambda: list(enemy_source_fn() or []))
        keep("map", "bridges", lambda: view.get_all_bridges())
        keep("map", "functional_bridge_uvts", lambda: list(view.get_functional_bridges_uvts() or []))
        keep("map", "airports", lambda: view.get_airports_data())
        # Fail closed to public marker fields only: the raw native marker
        # objects include hq_id, which the map marker does not display.
        keep("map", "intel_markers", lambda: _public_intel_markers(view.get_intel_markers(False)))
        keep("map", "out_of_supply_hubs", lambda: view.get_ct_supply_hubs_out_of_supply())
        rivers_value, rivers_error = _info_call(lambda: _rivers_and_bridges_value(view))
        if rivers_error:
            errors["map.bridges_and_rivers"] = rivers_error
        else:
            result.setdefault("map", {})["bridges_and_rivers"] = _clip_sequences(rivers_value)

    if "overlays" in chosen:
        keep("overlays", "weather", lambda: _weather_overlay(view))
        keep("overlays", "movement", lambda: _movement_overlay(view))
        keep("overlays", "own_supply_view", lambda: _normalise_supply_overlay(view.get_supply_values(True)))
        keep("overlays", "enemy_supply_view", lambda: _normalise_supply_overlay(view.get_supply_values(False)))

    if "topbar" in chosen:
        topbar_value, topbar_error = _info_call(lambda: _topbar_info(view))
        if topbar_error:
            errors["topbar"] = topbar_error
        else:
            result["topbar"] = topbar_value

    if "logistics" in chosen:
        keep("logistics", "available_trucks", lambda: view.get_available_trucks())
        keep("logistics", "trucks", lambda: view.get_available_trucks_list(view.phase))
        if "trucks" in result.get("logistics", {}):
            result["logistics"]["trucks_now_and_next_three_turns"] = result[
                "logistics"
            ]["trucks"]
            result["logistics"]["trucks_note"] = (
                "trucks is the native array: now, next turn, in two turns, "
                "in three turns."
            )
        # The proxy delegates to Game.conference_elite_store_deploy().deploy_store;
        # in a standalone scenario (or when no elite store exists) the native
        # provider is None and dereferencing it raises "'NoneType' ... deploy_store".
        # That is "no elite store on this game", not a failed logistics section.
        try:
            elite_store = view.elite_store_deployable()
        except AttributeError as exc:
            if "deploy_store" not in str(exc):
                errors["logistics.elite_store_deployable"] = f"{type(exc).__name__}: {exc}"
            else:
                result.setdefault("logistics", {})["elite_store_deployable"] = None
                result["logistics"]["elite_store_available"] = False
                result["logistics"]["elite_store_note"] = (
                    "No elite replacement store is available for this game/scenario "
                    "(native conference_elite_store() returned None)."
                )
        except Exception as exc:
            errors["logistics.elite_store_deployable"] = f"{type(exc).__name__}: {exc}"
        else:
            result.setdefault("logistics", {})["elite_store_deployable"] = _jsonable(elite_store)
            result["logistics"]["elite_store_available"] = elite_store is not None
        elite_units: set[int] = set()
        elite_options: list[dict[str, Any]] = []
        for unit in view.get_visible_units():
            if str(unit.faction) != str(view.view_faction):
                continue
            try:
                elite_fp = view.elite_store_deployable_to_unit(int(unit.id))
            except Exception:
                continue
            for fp_item in _iter_fp_items(elite_fp):
                if not bool(getattr(fp_item, "allow", False)):
                    continue
                elite_units.add(int(unit.id))
                elite_options.append(
                    {
                        "unit_id": int(unit.id),
                        "unit_name": _loc(app, getattr(unit, "name_brief", None)),
                        "fp_identifier": str(getattr(fp_item, "ident", "") or ""),
                        "details": _jsonable(fp_item),
                    }
                )
        result.setdefault("logistics", {})["elite_store_eligible_unit_ids"] = sorted(elite_units)
        result["logistics"]["elite_replacement_options"] = elite_options

    if "rewards" in chosen:
        pending: list[dict[str, Any]] = []
        try:
            for item in view.get_pending_cards() or []:
                ctype = str(getattr(item, "card_type", "") or "")
                uid = _jsonable(getattr(item, "unit_id", None))
                entry: dict[str, Any] = {"card_type": ctype, "unit_id": uid}
                try:
                    card_type = view.get_card_type(ctype)
                    entry["title"] = _loc(app, getattr(card_type, "title", None))
                    entry["subtitle"] = _loc(app, getattr(card_type, "subtitle", None))
                except Exception:
                    pass
                pending.append(entry)
            result["pending_cards"] = pending
        except Exception as exc:
            errors["rewards.pending_cards"] = f"{type(exc).__name__}: {exc}"

    if "hq_upgrades" in chosen:
        upgrades: list[dict[str, Any]] = []
        try:
            pending_ids = sorted(int(hid) for hid in (view.hq_upgrades_pending() or set()))
        except Exception as exc:
            errors["hq_upgrades.pending"] = f"{type(exc).__name__}: {exc}"
            pending_ids = []
        for hid in pending_ids:
            entry: dict[str, Any] = {"hq_id": hid}
            try:
                hq = view.get_hq(hid)
                if hq is not None:
                    entry["hq_name"] = _loc(app, getattr(hq, "name_brief", None))
            except Exception:
                pass
            raw, error = _info_call(lambda hid=hid: view.get_next_hq_upgrade(hid))
            if error:
                errors[f"hq_upgrades.{hid}"] = error
            else:
                entry["options"] = raw
            upgrades.append(entry)
        result["hq_upgrades"] = upgrades

    if "history" in chosen:
        try:
            # Do not pass this through _info_call(): its second _jsonable()
            # pass hits the depth limit on nested route coordinate arrays.
            result["history"] = _history_from_view(app, view, limit=50)
        except Exception as exc:
            errors["history"] = f"{type(exc).__name__}: {exc}"

    if "debrief" in chosen:
        try:
            result["debrief"] = _final_result(view)
        except Exception as exc:
            errors["debrief"] = f"{type(exc).__name__}: {exc}"

    if errors:
        result["errors"] = errors
    return result


def get_extra_info(app: Any, seat: str, include: list[str] | None = None) -> dict[str, Any]:
    _ctrl, view = _require_agent_turn(app, seat, allow_finished=True)
    return _extra_info_from_view(app, view, include)


def _history_actor_is_own(view: Any, record: Any) -> bool:
    """Conservative actor check used only if HistoryProxy is unavailable."""
    typ = str(getattr(record, "ar_type", ""))
    if typ in {"start_turn", "end_turn", "deployment_start", "deployment_end"}:
        return True
    actor: Any = None
    if typ == "combat":
        actor = getattr(record, "att_id", None)
    elif hasattr(record, "unit_id"):
        actor = getattr(record, "unit_id", None)
    elif hasattr(record, "hq_id"):
        actor = getattr(record, "hq_id", None)
    if actor is None:
        return False
    try:
        game = view._game
        if typ == "combat" or hasattr(record, "unit_id"):
            obj = game.get_unit(int(actor))
        else:
            obj = game.get_hq(int(actor))
        return obj is not None and str(obj.faction) == str(view.view_faction)
    except Exception:
        return False


def _is_finished_view(view: Any) -> bool:
    """True only for the game's own frozen, post-game state.

    History is deliberately fog-safe while a game is live.  Once the game has
    ended, there is no remaining adversarial information to protect and the
    player may inspect the complete action timeline of both sides.  Fail
    closed when a minimal/test view cannot report its finished state.
    """
    try:
        return bool(view.is_game_finished())
    except Exception:
        return False


def _reload_saved_terminal_history_page(history: Any) -> bool:
    """Reopen the terminal page that native end-of-turn saved and then cleared.

    Native ``EndTurn.apply()`` calls ``save_archive_ar_list()`` and replaces
    the live ``game.ar_list`` with an empty list.  A fresh ``HistoryProxy``
    copies that empty live list for its current page.  Normal native history
    navigation gets the saved page back through ``_set_on_turn()``; simply
    walking backwards from a fresh proxy never visits it.

    Only an empty terminal page is reloaded.  If a scenario ended mid-turn,
    the live list still holds its unsaved actions and must not be replaced by
    an older archive snapshot.
    """
    if list(getattr(history, "_ar_list", []) or []):
        return False
    set_on_turn = getattr(history, "_set_on_turn", None)
    if not callable(set_on_turn):
        return False
    turn = int(getattr(history, "_current_turn"))
    phase = int(getattr(history, "_current_phase"))
    set_on_turn(turn, phase)
    return bool(getattr(history, "_ar_list", None))


def _history_from_view(
    app: Any,
    view: Any,
    *,
    limit: int = 50,
    since_ordinal: int | None = None,
) -> dict[str, Any]:
    """Return the game's native action history, grouped by turn/phase.

    The public HistoryProxy is the same object the History UI uses: it loads
    start-of-turn snapshots and can step backwards through prior turns.  While
    a game is live, only this seat's action details are returned; opposing
    records are redacted so raw routes cannot bypass fog of war.  Once the game
    has finished, its frozen state is no longer adversarial: return the
    complete, chronological action timeline of both sides.  If HistoryProxy is
    unavailable (pure unit tests), fall back to the current game's ar_list.
    """
    own_faction = str(view.view_faction)
    postgame_full = _is_finished_view(view)
    limit = max(1, min(int(limit), 200))
    groups: list[dict[str, Any]] = []
    total = 0
    source = "native_history_proxy"
    collected: list[dict[str, Any]] = []
    seen_groups: set[tuple[int, int]] = set()
    terminal_page_reloaded = False
    try:
        history = app.ctrl.world_ctrl.game_proxy.get_history_proxy()
        if postgame_full:
            # EndTurn.apply() archives the completed turn before clearing the
            # live ar_list.  On the final Axis phase no next turn starts, so
            # the fresh proxy starts empty unless its terminal page is reopened.
            terminal_page_reloaded = _reload_saved_terminal_history_page(history)
        while True:
            turn = int(getattr(history, "_current_turn", 0))
            phase = int(getattr(history, "_current_phase", 0))
            marker = (turn, phase)
            if marker in seen_groups:
                if not history.has_prev_turn():
                    break
                history.set_prev_turn()
                continue
            seen_groups.add(marker)
            actor = str(getattr(history, "phasing_faction", "") or "")
            own_phase = actor == own_faction
            raw_records = list(getattr(history, "_ar_list", []) or [])
            public_records: list[dict[str, Any]] = []
            for record in raw_records:
                entry = _public_history_record(
                    record,
                    own=own_phase,
                    turn=turn,
                    phase=phase,
                    actor_faction=actor,
                    reveal=postgame_full,
                )
                if entry is None:
                    continue
                public_records.append(entry)
                total += 1
            if public_records:
                groups.append(
                    {
                        "turn": turn,
                        "phase": phase,
                        "actor_faction": actor,
                        "records": public_records,
                    }
                )
                collected.extend(public_records)
                if not postgame_full and len(collected) >= limit:
                    break
            if not history.has_prev_turn():
                break
            history.set_prev_turn()
    except Exception:
        source = "current_ar_list"
        groups = []
        collected = []
        total = 0
        records = list(getattr(view._game, "ar_list", []) or [])
        public_records = []
        for record in records:
            ordinal = int(getattr(record, "ar_ord", -1))
            if since_ordinal is not None and ordinal <= int(since_ordinal):
                continue
            entry = _public_history_record(
                record,
                own=_history_actor_is_own(view, record),
                turn=int(view.turn),
                phase=int(view.phase),
                reveal=postgame_full,
            )
            if entry is not None:
                public_records.append(entry)
        if public_records:
            groups.append(
                {
                    "turn": int(view.turn),
                    "phase": int(view.phase),
                    "actor_faction": own_faction,
                    "records": public_records,
                }
            )
            collected = public_records
            total = len(public_records)
    groups.reverse()
    collected.sort(key=lambda item: int(item.get("ordinal", -1)))
    if since_ordinal is not None:
        collected = [
            item
            for item in collected
            if int(item.get("ordinal", -1)) > int(since_ordinal)
        ]
    if len(collected) > limit and not postgame_full:
        collected = collected[-limit:]
    selected_ordinals = {int(entry.get("ordinal", -1)) for entry in collected}
    for group in groups:
        group["records"] = [
            entry
            for entry in group["records"]
            if int(entry.get("ordinal", -1)) in selected_ordinals
        ]
        if postgame_full:
            group["record_count"] = len(group["records"])
    groups = [group for group in groups if group["records"]]
    result = {
        "source": source,
        "records": collected,
        "groups": groups,
        "returned": len(collected),
        "total_records": total,
        "revision": _revision(view),
        "turn": int(view.turn),
        "mode": "postgame_full_replay" if postgame_full else "fog_safe",
        "fog_redacted": not postgame_full,
        "complete": bool(postgame_full and since_ordinal is None),
        "note": (
            "Post-game complete action timeline for both sides, in chronological "
            "order, read through the game's native HistoryProxy after the game "
            "finished. Opposing rows use visibility='postgame_full' and the same "
            "raw record schema as own rows; this is data replay, not a native "
            "animation or a reconstructed save."
            if postgame_full
            else "Native action history in chronological order, read through the "
            "game's HistoryProxy. Only this seat's own-phase action details are "
            "included; opponent details are redacted to preserve fog of war."
        ),
    }
    if terminal_page_reloaded:
        result["terminal_snapshot_reloaded_from_archive"] = True
    if postgame_full:
        actor_counts: dict[str, int] = {}
        action_counts: dict[str, int] = {}
        for entry in collected:
            actor_key = str(entry.get("actor_faction") or "unknown")
            actor_counts[actor_key] = actor_counts.get(actor_key, 0) + 1
            record = entry.get("record")
            action_key = (
                str(record.get("ar_type", "unknown"))
                if isinstance(record, dict)
                else "unknown"
            )
            action_counts[action_key] = action_counts.get(action_key, 0) + 1
        result["actor_counts"] = actor_counts
        result["action_type_counts"] = action_counts
        result["turn_range"] = (
            {
                "first": min(int(group["turn"]) for group in groups),
                "last": max(int(group["turn"]) for group in groups),
            }
            if groups
            else None
        )
    return result


def _public_history_record(
    record: Any,
    *,
    own: bool,
    turn: int,
    phase: int,
    actor_faction: str | None = None,
    reveal: bool = False,
) -> dict[str, Any] | None:
    ordinal = int(getattr(record, "ar_ord", -1))
    if not own and not reveal:
        return {
            "ordinal": ordinal,
            "turn": turn,
            "phase": phase,
            "visibility": "opponent_redacted",
            "record": {"ar_ord": ordinal, "redacted": True},
        }
    raw = (
        _jsonable(vars(record), depth=-8)
        if hasattr(record, "__dict__")
        else _jsonable(record, depth=-8)
    )
    raw = _decode_native_sequences(raw)
    if not reveal and isinstance(raw, dict):
        raw.pop("retreat_route_hidden_steps", None)
    if not reveal and isinstance(raw, dict) and raw.get("retreat_route") is not None:
        # Historical per-turn fog is not reconstructable from today's view, so
        # a live own-action history read fails closed for retreat paths.  The
        # immediate execute_action receipt is filtered with the event-time
        # viewer fog; the post-game replay is explicitly full reveal.
        raw["retreat_route"] = None
        raw["retreat_route_redacted"] = True
        raw["retreat_route_visibility"] = "live_history_fail_closed"
    if isinstance(raw, dict) and isinstance(raw.get("route"), list):
        route: list[list[int]] = []
        for point in raw["route"]:
            if isinstance(point, str):
                try:
                    point = ast.literal_eval(point)
                except (ValueError, SyntaxError, MemoryError):
                    continue
            try:
                route.append([int(point[0]), int(point[1])])
            except (TypeError, ValueError, IndexError):
                continue
        raw["route"] = route
    entry = {
        "ordinal": ordinal,
        "turn": turn,
        "phase": phase,
        "visibility": "postgame_full" if reveal else "own_action",
        "record": raw,
    }
    if reveal:
        entry["actor_faction"] = actor_faction
    return entry


def _decode_native_sequences(value: Any) -> Any:
    """Decode coordinate arrays that the native stored history saved as text."""
    if isinstance(value, str) and len(value) <= 4096 and value[:1] in "[({":
        try:
            parsed = ast.literal_eval(value)
        except (ValueError, SyntaxError, MemoryError):
            return value
        if not isinstance(parsed, str):
            return _decode_native_sequences(parsed)
        return value
    if isinstance(value, list):
        return [_decode_native_sequences(item) for item in value]
    if isinstance(value, tuple):
        return [_decode_native_sequences(item) for item in value]
    if isinstance(value, dict):
        return {key: _decode_native_sequences(item) for key, item in value.items()}
    if isinstance(value, bool) or value is None or isinstance(value, (int, str)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if hasattr(value, "tolist"):
        try:
            return _decode_native_sequences(value.tolist())
        except Exception:
            pass
    if hasattr(value, "item"):
        try:
            return _decode_native_sequences(value.item())
        except Exception:
            pass
    return value


def get_history(
    app: Any,
    seat: str,
    *,
    limit: int = 50,
    since_ordinal: int | None = None,
) -> dict[str, Any]:
    _ctrl, view = _require_agent_turn(app, seat)
    return _history_from_view(
        app, view, limit=limit, since_ordinal=since_ordinal
    )


_HQ_ARG_FIELDS = {
    "no_retreat": ("hq_id", "unit_id"),
    "entrenchment": ("hq_id", "unit_id"),
    "rearguard": ("hq_id", "unit_id"),
    "elastic_defense": ("hq_id", "unit_id"),
    "supply_emergency": ("hq_id", "unit_id"),
    "supply_dump": ("hq_id", "unit_id"),
    "motor_pool": ("hq_id", "unit_id"),
    "pindown": ("hq_id", "unit_id", "target_id"),
    "set_piece_attack": ("hq_id", "unit_id", "target_id"),
    "suppressive_fire": ("hq_id", "unit_id", "target_id"),
    "assault_crossing": ("hq_id", "unit_id", "target_id"),
    "recon_in_force": ("hq_id", "unit_id", "to"),
    "river_crossing": ("hq_id", "unit_id", "to"),
    "bridge_repair": ("hq_id", "uvt"),
    "bridge_destroy": ("hq_id", "uvt"),
    "bridge_create": ("hq_id", "uvt"),
    "hq_move": ("hq_id", "to"),
    "reorg": ("hq_id", "unit_id", "fp_identifier"),
    "deploy": ("hq_id", "unit_id", "fp_identifier"),
    "transfer": ("hq_id", "unit_id", "to_unit_id", "fp_identifier"),
    "security_unit": ("hq_id", "nationality", "to", "steps"),
}


def _normalise_hq_lookup(kind: str, action: dict[str, Any]) -> dict[str, Any]:
    result: dict[str, Any] = {"kind": kind}
    for field in _HQ_ARG_FIELDS[kind]:
        if field not in action:
            raise DomainError("invalid_argument", f"Action {kind!r} requires {field!r}.")
        value = action[field]
        if field in {"to"}:
            value = list(_edge_uv(value))
        elif field == "uvt":
            normalized_uvt = _normalise_native_uvt(value)
            if normalized_uvt is None:
                raise DomainError(
                    "invalid_argument",
                    "uvt must be [u, v, direction] as three nonnegative integers; direction is 0, 1, or 2.",
                    {"uvt": _jsonable(value)},
                )
            value = list(normalized_uvt)
        elif field in {"hq_id", "unit_id", "target_id", "to_unit_id", "steps"}:
            value = int(value)
        else:
            value = str(value)
        result[field] = value
    return result


def _hq_match(app: Any, view: Any, action: dict[str, Any]) -> dict[str, Any]:
    kind = str(action.get("kind", ""))
    if kind not in _HQ_ARG_FIELDS:
        raise DomainError("unsupported_action", f"Unsupported HQ action kind: {kind!r}")
    lookup = _normalise_hq_lookup(kind, action)
    hid = lookup["hq_id"]
    internal, unsupported = _hq_internal_options(view, hid)
    matches = []
    for item in internal:
        public = item["public"]
        if public.get("kind") != kind:
            continue
        if all(public.get(field) == value for field, value in lookup.items() if field != "kind"):
            matches.append(item)
    if not matches:
        message = f"The HQ action {kind!r} with those arguments is not currently legal."
        if kind in unsupported:
            message = f"The HQ action {kind!r} is available in the game but is not supported by this MCP version yet."
        raise DomainError("illegal_action", message, {"action": lookup})
    return matches[0]


_GLOBAL_ARG_FIELDS: dict[str, tuple[str, ...]] = {
    "air_attack": ("target_id",),
    "saturation_strike": ("target_id",),
    "flying_artillery": ("target_id",),
    "naval_bombardment": ("target_id",),
    "air_supply": ("unit_id",),
    "long_range_recon": ("to",),
    "precision_bombing": (),
    "naval_landing": ("unit_id", "to"),
    "para_drop": ("unit_id", "to"),
    "naval_assault": ("unit_id", "target_id"),
    "tactical_para_drop": ("card_position", "to"),
    "tactical_naval_landing": ("card_position", "to"),
    "tactical_naval_in_fow": ("card_position", "to"),
    "tactical_naval_assault": ("card_position", "target_id"),
    "play_card": ("card_position",),
    "recoup_card": ("card_position",),
    "change_card_position": ("from_position", "to_position"),
    "card_truck": ("card_position", "hq_id"),
    "power_hq": ("card_position", "hq_id"),
    "card_elite_store": ("card_position",),
    "card_espionage": ("card_position",),
    "card_arty_prep": ("card_position",),
    "card_sabotage": ("card_position",),
    "enroute_hq": ("hq_id", "to"),
    "enroute_unit": ("unit_id", "to"),
    "deploy_truck": ("to",),
    "reorg_truck": ("to",),
    "elite_store_deploy_to_unit": ("unit_id", "fp_identifier"),
    "hq_upgrade": ("hq_id", "upgrade"),
    "add_pending_card": ("position", "card_type", "unit_id"),
}

_PLAY_CARD_META_TYPES = {
    "air_attack",
    "air_fleet",
    "air_hq",
    "air_supply",
    "long_range_recon",
    "saturation_strike",
    "naval_bombardment",
    "precision_bombing",
    "flying_artillery",
}


def _normalise_special_lookup(kind: str, action: dict[str, Any]) -> dict[str, Any]:
    if kind not in _GLOBAL_ARG_FIELDS:
        raise DomainError("unsupported_action", f"Unsupported strategic action kind: {kind!r}")
    if kind in {"precision_bombing", "card_sabotage"}:
        lookup: dict[str, Any] = {"kind": kind}
        if kind == "card_sabotage":
            if "card_position" not in action:
                raise DomainError("invalid_argument", "card_sabotage requires card_position.")
            lookup["card_position"] = int(action["card_position"])
        has_uv = "uv" in action and action["uv"] is not None
        has_uvt = "uvt" in action and action["uvt"] is not None
        if has_uv == has_uvt:
            raise DomainError("invalid_argument", f"{kind} requires exactly one of uv or uvt.")
        if has_uv:
            lookup["uv"] = list(_edge_uv(action["uv"]))
        else:
            try:
                lookup["uvt"] = [int(value) for value in action["uvt"]]
            except (TypeError, ValueError) as exc:
                raise DomainError("invalid_argument", "uvt must be a list of integers.") from exc
        return lookup
    lookup = {"kind": kind}
    for field in _GLOBAL_ARG_FIELDS[kind]:
        if field not in action:
            raise DomainError("invalid_argument", f"Action {kind!r} requires {field!r}.")
        value = action[field]
        if field == "to":
            value = list(_edge_uv(value))
        elif field in {
            "unit_id",
            "target_id",
            "hq_id",
            "card_position",
            "from_position",
            "to_position",
            "position",
        }:
            if field == "unit_id" and kind == "add_pending_card" and value is None:
                value = None
            else:
                value = int(value)
        else:
            value = str(value)
        lookup[field] = value
    return lookup


def _normalise_set_trucks(action: dict[str, Any]) -> list[tuple[tuple[int, int], int]]:
    """Normalise a batch supply edit into the native [(uv, delta), ...] shape.

    This is the same argument the native Supply Network editor sends when its
    Accept button is pressed (GameProxy.action_set_trucks).  ``delta`` is a
    change, not a final truck count: +1 adds one truck to a hub (or creates a
    hub), -1 removes one.  One call is atomic and its validation/undo follow
    the game's own SetTrucks action.
    """
    raw = action.get("changes")
    if raw is None:
        raw = action.get("trucks")
    if not isinstance(raw, list) or not raw:
        raise DomainError(
            "invalid_argument",
            "set_trucks requires a non-empty 'changes' array of {uv:[u,v], delta:int}.",
        )
    pairs: list[tuple[tuple[int, int], int]] = []
    positions: set[tuple[int, int]] = set()
    for index, item in enumerate(raw):
        if isinstance(item, dict):
            uv_raw = item.get("uv", item.get("to"))
            delta_raw = item.get("delta", item.get("diff"))
        elif isinstance(item, (list, tuple)) and len(item) == 2:
            uv_raw, delta_raw = item
        else:
            raise DomainError(
                "invalid_argument",
                f"changes[{index}] must be {{uv:[u,v], delta:int}} or [[u,v], delta].",
            )
        try:
            uv = _edge_uv(uv_raw)
            if isinstance(delta_raw, bool):
                raise ValueError("boolean is not a truck delta")
            delta = int(delta_raw)
        except DomainError:
            raise
        except Exception as exc:
            raise DomainError(
                "invalid_argument",
                f"changes[{index}] must contain a legal uv and integer delta.",
            ) from exc
        if delta == 0:
            raise DomainError(
                "invalid_argument",
                f"changes[{index}] has delta 0; omit unchanged hubs from the batch.",
            )
        if uv in positions:
            raise DomainError(
                "invalid_argument",
                f"changes lists position {list(uv)} more than once.",
            )
        positions.add(uv)
        pairs.append((uv, delta))
    return pairs


def _possible_supply_hub_data(view: Any) -> dict[str, Any]:
    """Normalise the native possible-supply-hub payload.

    The real GameProxy method returns a namespace:
    ``traffic`` = valid new-hub positions, ``hubs`` = existing hubs that can
    accept another truck, ``stragglers`` = excluded positions.  Older/simpler
    test doubles return a plain position iterable, which is still accepted as
    the list of new-hub positions.
    """
    result: dict[str, Any] = {
        "new_hub_positions": [],
        "reinforceable_hub_positions": [],
        "blocked_by_stragglers": [],
        "shape": "unavailable",
        "error": None,
    }
    try:
        raw = view.possible_supply_hub_positions()
    except Exception as exc:
        result["error"] = f"{type(exc).__name__}: {exc}"
        return result
    traffic = getattr(raw, "traffic", None)
    hubs = getattr(raw, "hubs", None)
    stragglers = getattr(raw, "stragglers", None)
    if traffic is None and hubs is None:
        traffic = raw
        hubs = []
        result["shape"] = "iterable"
    else:
        result["shape"] = "native_namespace"
    for key, value in (
        ("new_hub_positions", traffic),
        ("reinforceable_hub_positions", hubs),
        ("blocked_by_stragglers", stragglers),
    ):
        # The native router is already scoped to the current phase: traffic
        # excludes existing hubs, stragglers, prepositioned assets and
        # unplayable cells; hubs are existing hubs with spare truck capacity.
        result[key] = [
            [int(uv[0]), int(uv[1])] for uv in _position_tuples(value)
        ]
    return result


def _supply_network_snapshot(view: Any) -> dict[str, Any]:
    """Current state needed to compose a native atomic supply-network edit."""
    trucks = _jsonable(list(view.get_available_trucks_list(view.phase) or []))
    hubs: list[dict[str, Any]] = []
    try:
        visible_hubs = list(view.get_visible_supply_hubs() or [])
    except Exception:
        visible_hubs = []
    for hub in visible_hubs:
        try:
            uv = _edge_uv(getattr(hub, "uv"))
            if not _owner_matches_view(view, view.get_uv_owner(uv)):
                continue
            hubs.append(
                {
                    "uv": list(uv),
                    "trucks": _jsonable(getattr(hub, "trucks", None)),
                }
            )
        except Exception:
            continue
    hubs.sort(key=lambda item: (item["uv"][1], item["uv"][0]))
    deployable_positions: list[list[int]] = []
    reinforceable_positions: list[list[int]] = []
    hub_probe_error: str | None = None
    try:
        if int(view.get_available_trucks() or 0) > 0:
            hub_data = _possible_supply_hub_data(view)
            deployable_positions = hub_data["new_hub_positions"]
            reinforceable_positions = hub_data["reinforceable_hub_positions"]
            hub_probe_error = hub_data.get("error")
    except Exception:
        pass
    snapshot = {
        "available_trucks": _jsonable(view.get_available_trucks()),
        "trucks_now_and_next_three_turns": trucks,
        "owned_hubs": hubs,
        "possible_new_hub_positions": deployable_positions,
        "reinforceable_hub_positions": reinforceable_positions,
        "how_to_edit": (
            "Submit kind='set_trucks', changes=[{uv:[u,v],delta:int}, ...]. "
            "delta is the truck change (+1 adds/deploys, -1 removes/reorgs); "
            "all entries are applied atomically by the same native SetTrucks "
            "action used by the Supply Network Accept button. possible_new_hub_positions "
            "are for delta>0 at a new site; reinforceable_hub_positions already have "
            "a hub and can receive delta>0. uoc2_preview_action is a read-only native "
            "check and draft simulation. Optional action.bbox limits changed cells. Nothing is applied."
        ),
    }
    if hub_probe_error:
        snapshot["position_probe_error"] = hub_probe_error
    return snapshot


def _preview_set_trucks(view: Any, action: dict[str, Any]) -> dict[str, Any]:
    pairs = _normalise_set_trucks(action)
    # Build the Action value directly and call only SetTrucks.check_action.
    # Never call game.action_set_trucks()/GameProxy.action_set_trucks here:
    # Game.action_* wrappers APPLY the action and advance ar_ord.  Doing that
    # in the old implementation caused two previews to consume trucks and
    # turn revision 3:0:151 into 3:0:153 before anyone executed the batch.
    error: str | None = None
    native_checked = False
    try:
        from uoc2.state.game.actions import ar_type_2_class  # type: ignore
        from types import SimpleNamespace

        game = view._game
        native_trucks = [((int(uv[0]), int(uv[1])), int(delta)) for uv, delta in pairs]
        raw = SimpleNamespace(ar_type="set_trucks", trucks=native_trucks)
        action_class = ar_type_2_class["set_trucks"]
        obj = action_class(raw, bool(view.is_in_deployment_phase()), complete=False)
        obj.check_action(game)
        native_checked = True
    except ImportError:
        pass
    except Exception as exc:
        error = f"{type(exc).__name__}: {exc}"
    if error:
        raise DomainError("illegal_action", f"The supply edit is not legal: {error}", {"action": action})
    bbox = _support_box(action.get("bbox"))
    try:
        simulation = _simulate_trucks(view, pairs, bbox)
    except Exception as exc:
        simulation = {"available": False, "reason": type(exc).__name__}
    return {
        "legal": True,
        "simulation": simulation,
        "native_checked": native_checked,
        "read_only": True,
        "kind": "set_trucks",
        "changes": [{"uv": list(uv), "delta": delta} for uv, delta in pairs],
        "net_truck_change": sum(delta for _, delta in pairs),
        "explanation": (
            "Native SetTrucks.check_action accepted this batch. Nothing was applied; "
            "the revision and truck pool are unchanged. Use execute_action to apply it."
            if native_checked
            else "Structure is valid only; nothing was applied. The native SetTrucks action revalidates on execute."
        ),
        "revision": _revision(view),
    }


def _l10n(app: Any, value: Any) -> str | None:
    if value is None:
        return None
    text = str(value)
    try:
        if app.locale.has_str_id(text):
            return str(app.locale.get(text))
    except Exception:
        pass
    return text


def _card_summary(app: Any, card: Any, *, position: int | None = None) -> dict[str, Any]:
    return {
        "position": int(position if position is not None else getattr(card, "position", 0)),
        "meta_type": str(getattr(card, "meta_type", "")),
        "title": _l10n(app, getattr(card, "title", None)),
        "subtitle": _l10n(app, getattr(card, "subtitle", None)),
        "description": _l10n(app, getattr(card, "description", None)),
        "faction": str(getattr(card, "faction", "")),
        "reward": str(getattr(card, "reward", "")),
        "theater_asset": _jsonable(getattr(card, "theater_asset", None)),
        "has_unit": bool(getattr(card, "has_unit", False)),
        "unit_id": _jsonable(getattr(card, "unit_id", None)),
        "used": bool(getattr(card, "used", False)),
        "persistent": bool(getattr(card, "persistent", False)),
        "cost": _jsonable(getattr(card, "cost", None)),
        "recoup": _jsonable(getattr(card, "recoup", None)),
    }


def _strike_forecast(app: Any, view: Any, asset: str, target_uv: Any) -> dict[str, Any] | None:
    """Native odds/shift information for assets that expose a forecast helper."""
    try:
        uv = _edge_uv(target_uv)
        if asset == "naval_bombardment":
            odds = view.get_naval_bombardment_shift(uv)
        elif asset in {"air_attack", "saturation_strike", "flying_artillery"}:
            odds = view.get_air_attack_shift(asset, uv)
        else:
            return None
    except Exception:
        return None
    if odds is None:
        return None
    payload: dict[str, Any] = {}
    try:
        summary = _combat_summary(app, odds, view)
        payload["game_forecast"] = _combat_forecast(summary)
    except Exception:
        pass
    payload["native_odds"] = _jsonable(odds)
    if asset == "saturation_strike":
        try:
            payload["danger_uvs"] = _jsonable(list(view.get_saturation_danger_uvs(uv) or []))
        except Exception:
            pass
    return payload


def _special_internal_options(
    app: Any, view: Any
) -> tuple[list[dict[str, Any]], list[str], dict[str, Any]]:
    """Enumerate theater assets, prepositioned landing/drop assets and hand cards."""
    internal: list[dict[str, Any]] = []
    unsupported: list[str] = []
    context: dict[str, Any] = {
        "theater_assets": [],
        "cards_in_hand": [],
        "card_store": [],
        "prepositioned_assets": [],
        "enroute_hqs": [],
        "enroute_units": [],
        "enemy_enroute_hqs": [],
        "enemy_enroute_units": [],
        "logistics": {},
        "supply_network": {},
        "pending_cards": [],
        "hq_upgrades": [],
    }

    def add(group: str, public: dict[str, Any], fn_name: str, *args: Any, **kwargs: Any) -> None:
        internal.append(
            {
                "group": group,
                "public": _jsonable(public),
                "fn_name": "action_" + fn_name,
                "args": tuple(args),
                "kwargs": dict(kwargs),
            }
        )

    asset_infos = list(view.get_theater_assets() or [])
    for info in asset_infos:
        asset = str(info.asset)
        remaining_turn = getattr(info, "remaining_uses_turn", None)
        remaining_total = getattr(info, "remaining_uses_total", None)
        available = remaining_turn is None or int(remaining_turn) > 0
        context["theater_assets"].append(
            {
                "asset": asset,
                "remaining_uses_turn": _jsonable(remaining_turn),
                "remaining_uses_total": _jsonable(remaining_total),
                "uses_per_turn": _jsonable(getattr(info, "uses_per_turn", None)),
            }
        )
        if not available:
            continue
        if asset in {"air_attack", "saturation_strike", "flying_artillery"}:
            targets = [int(getattr(item, "id", item)) for item in (view.get_air_attackable_units(asset) or [])]
            for target_id in sorted(set(targets)):
                target = view.get_unit(target_id)
                if target is None or target.faction == view.view_faction:
                    continue
                public = {
                    "kind": asset,
                    "target_id": target_id,
                    "target_name": _loc(app, target.name_brief),
                    "target_uv": _jsonable(target.uv),
                }
                forecast = _strike_forecast(app, view, asset, target.uv)
                if forecast:
                    public.update(forecast)
                add("theater_assets", public, asset, target_id)
        elif asset == "naval_bombardment":
            # Use only the dedicated range-aware helper. The generic
            # get_air_attackable_units() is intentionally broad (visible
            # non-phasing units) and used to add out-of-range naval targets.
            target_ids = {
                int(getattr(raw, "id", raw))
                for raw in (view.get_naval_bombardment_units() or [])
            }
            for target_id in sorted(target_ids):
                target = view.get_unit(target_id)
                if target is None or target.faction == view.view_faction:
                    continue
                public = {
                    "kind": "naval_bombardment",
                    "target_id": target_id,
                    "target_name": _loc(app, target.name_brief),
                    "target_uv": _jsonable(target.uv),
                }
                forecast = _strike_forecast(app, view, "naval_bombardment", target.uv)
                if forecast:
                    public.update(forecast)
                add("theater_assets", public, "naval_bombardment", target_id)
        elif asset == "air_supply":
            for raw in sorted({int(getattr(item, "id", item)) for item in (view.get_air_suppliable_units() or [])}):
                unit = view.get_unit(raw)
                if unit is None or unit.faction != view.view_faction:
                    continue
                add(
                    "theater_assets",
                    {"kind": "air_supply", "unit_id": raw, "unit_name": _loc(app, unit.name_brief), "unit_uv": _jsonable(unit.uv)},
                    "air_supply",
                    raw,
                )
        elif asset == "long_range_recon":
            positions = []
            for uv in sorted(_full_terrain_data(view).keys()):
                try:
                    if view.is_long_range_recon_position(uv):
                        positions.append(_edge_uv(uv))
                except Exception:
                    continue
            for uv in positions:
                add(
                    "theater_assets",
                    {"kind": "long_range_recon", "to": list(uv)},
                    "long_range_recon",
                    uv,
                )
        elif asset == "precision_bombing":
            try:
                positions = view.get_precision_bombing_positions()
            except Exception:
                positions = None
            if positions is not None:
                bridges = getattr(positions, "bridges", {}) or {}
                for uvt in sorted(bridges.keys() if isinstance(bridges, dict) else bridges):
                    normalized = tuple(int(value) for value in uvt)
                    add(
                        "theater_assets",
                        {"kind": "precision_bombing", "uvt": list(normalized)},
                        "precision_bombing",
                        None,
                        normalized,
                    )
                for uv in sorted(getattr(positions, "supply_hubs", set()) or set()):
                    normalized = _edge_uv(uv)
                    add(
                        "theater_assets",
                        {"kind": "precision_bombing", "uv": list(normalized)},
                        "precision_bombing",
                        normalized,
                        None,
                    )
        else:
            unsupported.append(asset)

    # Prepositioned landing craft / para planes are how some scenarios deliver
    # units by sea or air outside the card system.
    try:
        prepositioned = list(view.get_visible_prepositioned_assets(faction=view.view_faction) or [])
    except Exception:
        try:
            prepositioned = [
                item for item in (view.get_visible_prepositioned_assets() or [])
                if str(getattr(item, "faction", "")) == view.view_faction
            ]
        except Exception:
            prepositioned = []
    for ppa in prepositioned:
        if not bool(getattr(ppa, "is_active", True)):
            continue
        kind_of_asset = str(getattr(ppa, "type", ""))
        unit = getattr(ppa, "unit", None)
        unit_id = getattr(ppa, "unit_id", None)
        if unit_id is None and unit is not None:
            unit_id = getattr(unit, "id", None)
        if unit_id is None:
            continue
        uid = int(unit_id)
        target_uvs = list(getattr(ppa, "target_uvs", None) or [])
        ppa_unit = unit
        if ppa_unit is None:
            try:
                ppa_unit = view.get_pp_asset_unit(ppa)
            except Exception:
                ppa_unit = None
        if ppa_unit is not None:
            try:
                ppa_unit = ppa_unit.get_view_object(view) if hasattr(ppa_unit, "get_view_object") else ppa_unit
            except Exception:
                pass
        unit_display_name = _l10n(app, getattr(ppa_unit, "name_brief", getattr(ppa_unit, "name", None)))
        context["prepositioned_assets"].append(
            {
                "id": _jsonable(getattr(ppa, "id", None)),
                "type": kind_of_asset,
                "unit_id": uid,
                "unit_name": unit_display_name,
                "unit_type": _jsonable(getattr(ppa_unit, "type", None)),
                "unit_equipment": _jsonable(getattr(ppa_unit, "equipment", None)),
                "unit_weak": _jsonable(getattr(ppa_unit, "weak", None)),
                "unit_experience": _jsonable(getattr(ppa_unit, "exp", getattr(ppa_unit, "xp", None))),
                "is_active": bool(getattr(ppa, "is_active", True)),
                "target_count": len(target_uvs),
            }
        )
        if kind_of_asset == "lci":
            for uv in target_uvs:
                destination = _edge_uv(uv)
                common = {
                    "unit_id": uid,
                    "unit_name": unit_display_name,
                    "to": list(destination),
                    "source_asset_id": _jsonable(getattr(ppa, "id", None)),
                }
                occupant_id = None
                try:
                    occupant_id = view.get_unit_id_at(destination)
                except Exception:
                    occupant_id = None
                if occupant_id is None:
                    add("prepositioned", {"kind": "naval_landing", **common}, "naval_landing", uid, destination)
                    continue
                try:
                    occupant_id = int(occupant_id)
                except (TypeError, ValueError):
                    continue
                occupant = view.get_unit(occupant_id)
                if occupant is None or str(occupant.faction) == view.view_faction:
                    # Never offer an unload onto an occupied hex. An unknown
                    # occupant is skipped too, because the game would reject it.
                    continue
                # Native NavalAssault permits only infantry that is neither
                # weak nor green. Those checks are on the embarked unit.
                not_infantry = bool(getattr(ppa_unit, "equipment", None))
                is_weak = bool(getattr(ppa_unit, "weak", False))
                experience = getattr(ppa_unit, "exp", getattr(ppa_unit, "xp", None))
                if ppa_unit is None or not_infantry or is_weak or experience == 0:
                    continue
                add(
                    "prepositioned",
                    {
                        "kind": "naval_assault",
                        **common,
                        "target_id": occupant_id,
                        "target_name": _loc(app, getattr(occupant, "name_brief", None)),
                    },
                    "naval_assault",
                    uid,
                    occupant_id,
                )
        elif kind_of_asset == "para_plane":
            positions = target_uvs
            if not positions:
                try:
                    positions = list(view.para_drop_positions() or [])
                except Exception:
                    positions = []
            for uv in positions:
                destination = _edge_uv(uv)
                add(
                    "prepositioned",
                    {
                        "kind": "para_drop",
                        "unit_id": uid,
                        "unit_name": unit_display_name,
                        "to": list(destination),
                        "source_asset_id": _jsonable(getattr(ppa, "id", None)),
                    },
                    "para_drop",
                    uid,
                    destination,
                )

    try:
        deck = view.get_deck_proxy()
    except Exception:
        deck = None
    if deck is not None:
        try:
            held_cards = list(deck.get_player_cards() or [])
        except Exception:
            held_cards = []
        for index, card in enumerate(held_cards, start=1):
            if card is None:
                continue
            position = int(getattr(card, "position", index) or index)
            summary = _card_summary(app, card, position=position)
            context["cards_in_hand"].append(summary)
            meta_type = str(getattr(card, "meta_type", "") or "")
            used = bool(getattr(card, "used", False))
            if used:
                continue
            can_use = True
            try:
                can_use = bool(deck.use_possible)
            except Exception:
                pass

            if meta_type in _PLAY_CARD_META_TYPES:
                if can_use:
                    add("cards", {"kind": "play_card", "card_position": position}, "play_card", position)
            elif meta_type in {"truck", "power_hq"}:
                if can_use:
                    try:
                        count = int(deck.get_special_use_count(position) or 0)
                    except Exception:
                        count = 0
                    for target_index in range(1, count + 1):
                        try:
                            info = deck.get_special_use_info(position, target_index)
                        except Exception:
                            continue
                        hq_id = info[0] if isinstance(info, (tuple, list)) else getattr(info, "hq_id", None)
                        if hq_id is None:
                            continue
                        if meta_type == "truck":
                            add(
                                "cards",
                                {"kind": "card_truck", "card_position": position, "hq_id": int(hq_id)},
                                "card_truck",
                                position,
                                int(hq_id),
                            )
                        else:
                            add(
                                "cards",
                                {"kind": "power_hq", "card_position": position, "hq_id": int(hq_id)},
                                "power_hq",
                                position,
                                int(hq_id),
                            )
            elif meta_type == "store":
                if can_use:
                    add("cards", {"kind": "card_elite_store", "card_position": position}, "card_elite_store", position)
            elif meta_type == "espionage":
                if can_use:
                    add("cards", {"kind": "card_espionage", "card_position": position}, "card_espionage", position)
            elif meta_type == "arty_prep":
                try:
                    allowed = bool(view.can_play_card_arty_prep())
                except Exception:
                    allowed = False
                if allowed:
                    add("cards", {"kind": "card_arty_prep", "card_position": position}, "card_arty_prep", position)
            elif meta_type == "sabotage":
                try:
                    positions = view.get_sabotage_positions()
                except Exception:
                    positions = None
                if positions is not None:
                    bridges = getattr(positions, "bridges", {}) or {}
                    for uvt in sorted(bridges.keys() if isinstance(bridges, dict) else bridges):
                        normalized = tuple(int(value) for value in uvt)
                        add(
                            "cards",
                            {"kind": "card_sabotage", "card_position": position, "uvt": list(normalized)},
                            "card_sabotage",
                            position,
                            None,
                            normalized,
                        )
                    for uv in sorted(getattr(positions, "supply_hubs", set()) or set()):
                        normalized = _edge_uv(uv)
                        add(
                            "cards",
                            {"kind": "card_sabotage", "card_position": position, "uv": list(normalized)},
                            "card_sabotage",
                            position,
                            normalized,
                            None,
                        )
            elif meta_type in {"tactical_para", "divisional_para"}:
                try:
                    positions = list(view.para_drop_positions() or [])
                except Exception:
                    positions = []
                for uv in positions:
                    destination = _edge_uv(uv)
                    add(
                        "cards",
                        {"kind": "tactical_para_drop", "card_position": position, "to": list(destination)},
                        "tactical_para_drop",
                        position,
                        destination,
                    )
            elif meta_type == "tactical_naval_assault":
                try:
                    positions = view.get_tactical_naval_positions() or {}
                except Exception:
                    positions = {}
                for uv, attack_type in sorted(positions.items()):
                    destination = _edge_uv(uv)
                    if attack_type == "naval_assault":
                        target_id = None
                        try:
                            target_id = view.get_unit_id_at(destination)
                        except Exception:
                            target_id = None
                        if target_id is None:
                            try:
                                target_id = int(view.get_enemy_unit_at(destination))
                            except Exception:
                                target_id = None
                        if target_id is None:
                            continue
                        add(
                            "cards",
                            {"kind": "tactical_naval_assault", "card_position": position, "target_id": int(target_id), "to": list(destination)},
                            "tactical_naval_assault",
                            position,
                            int(target_id),
                        )
                    elif attack_type == "naval_landing":
                        add(
                            "cards",
                            {"kind": "tactical_naval_landing", "card_position": position, "to": list(destination)},
                            "tactical_naval_landing",
                            position,
                            destination,
                        )
                    elif attack_type == "naval_in_fow":
                        add(
                            "cards",
                            {"kind": "tactical_naval_in_fow", "card_position": position, "to": list(destination)},
                            "tactical_naval_in_fow",
                            position,
                            destination,
                        )
            else:
                unsupported.append("card:" + (meta_type or "unknown"))

            if can_use:
                add("cards", {"kind": "recoup_card", "card_position": position}, "recoup_card", position)

        try:
            for slot in range(1, int(deck.get_card_deck_limit()) + 1):
                if deck.get_card_at_position(slot) is None:
                    continue
                for target_slot in range(1, int(deck.get_card_deck_limit()) + 1):
                    if target_slot == slot or deck.get_card_at_position(target_slot) is not None:
                        continue
                    add(
                        "cards",
                        {"kind": "change_card_position", "from_position": slot, "to_position": target_slot},
                        "change_card_position",
                        slot,
                        target_slot,
                    )
        except Exception:
            pass

        try:
            store_cards = list(deck.get_store_cards() or [])
        except Exception:
            store_cards = []
        for index, card in enumerate(store_cards, start=1):
            if card is not None:
                context["card_store"].append(_card_summary(app, card, position=index))

    # Supply trucks and elite replacement pool (read + executable options).
    try:
        truck_count = int(view.get_available_trucks())
    except Exception:
        truck_count = None
    try:
        truck_types = _jsonable(list(view.get_available_trucks_list(view.phase) or []))
    except Exception:
        truck_types = []
    logistics_context: dict[str, Any] = {
        "available_trucks": truck_count,
        "truck_types": truck_types,
        "elite_replacements": [],
    }
    context["logistics"] = logistics_context
    if truck_count:
        hub_data = _possible_supply_hub_data(view)
        for raw_uv in hub_data["new_hub_positions"]:
            try:
                uv = _edge_uv(raw_uv)
            except DomainError:
                continue
            add(
                "logistics",
                {"kind": "deploy_truck", "to": list(uv), "trucks_available": truck_count},
                "deploy_truck",
                uv,
            )
    try:
        visible_hubs = list(view.get_visible_supply_hubs() or [])
    except Exception:
        visible_hubs = []
    for hub in visible_hubs:
        try:
            uv = _edge_uv(getattr(hub, "uv"))
            if not _owner_matches_view(view, view.get_uv_owner(uv)):
                continue
        except Exception:
            continue
        add(
            "logistics",
            {
                "kind": "reorg_truck",
                "to": list(uv),
                "hub_trucks": _jsonable(getattr(hub, "trucks", None)),
            },
            "reorg_truck",
            uv,
        )
    seen_elite: set[tuple[int, str]] = set()
    for unit in view.get_visible_units():
        if str(unit.faction) != str(view.view_faction):
            continue
        try:
            elite_fp = view.elite_store_deployable_to_unit(int(unit.id))
        except Exception:
            elite_fp = None
        for fp_item in _iter_fp_items(elite_fp):
            if not bool(getattr(fp_item, "allow", False)):
                continue
            identifier = str(getattr(fp_item, "ident", "") or "")
            if not identifier or (int(unit.id), identifier) in seen_elite:
                continue
            seen_elite.add((int(unit.id), identifier))
            entry = {
                "unit_id": int(unit.id),
                "unit_name": _loc(app, getattr(unit, "name_brief", None)),
                "fp_identifier": identifier,
                "details": _jsonable(fp_item),
            }
            logistics_context["elite_replacements"].append(entry)
            add(
                "logistics",
                {"kind": "elite_store_deploy_to_unit", **entry},
                "elite_store_deploy_to_unit",
                int(unit.id),
                identifier,
            )

    # Pending campaign rewards can be placed into any currently empty card slot.
    empty_slots: list[int] = []
    if deck is not None:
        try:
            for slot in range(1, int(deck.get_card_deck_limit()) + 1):
                if deck.get_card_at_position(slot) is None:
                    empty_slots.append(slot)
        except Exception:
            empty_slots = []
    try:
        pending_cards = list(view.get_pending_cards() or [])
    except Exception:
        pending_cards = []
    for pending in pending_cards:
        card_type = str(getattr(pending, "card_type", "") or "")
        unit_id = getattr(pending, "unit_id", None)
        title = None
        try:
            card_def = view.get_card_type(card_type)
            title = _loc(app, getattr(card_def, "title", None))
        except Exception:
            pass
        entry = {"card_type": card_type, "unit_id": _jsonable(unit_id), "title": title}
        context["pending_cards"].append(entry)
        for slot in empty_slots:
            add(
                "pending_cards",
                {"kind": "add_pending_card", "position": slot, **entry},
                "add_pending_card",
                slot,
                card_type,
                unit_id,
            )

    # HQ upgrades: offer only enabled candidates exactly as the native dialog does.
    try:
        pending_upgrade_ids = sorted(int(hid) for hid in (view.hq_upgrades_pending() or set()))
    except Exception:
        pending_upgrade_ids = []
    for hid in pending_upgrade_ids:
        hq_name = None
        try:
            hq_obj = view.get_hq(hid)
            if hq_obj is not None:
                hq_name = _loc(app, getattr(hq_obj, "name_brief", None))
        except Exception:
            pass
        try:
            raw_upgrades = view.get_next_hq_upgrade(hid)
            upgrade_options = list(raw_upgrades) if isinstance(raw_upgrades, (list, tuple)) else ([raw_upgrades] if raw_upgrades else [])
        except Exception:
            upgrade_options = []
        for option in upgrade_options:
            upgrade_type = str(getattr(option, "type", "") or "")
            if not upgrade_type or not bool(getattr(option, "enabled", False)):
                continue
            entry = {
                "hq_id": hid,
                "hq_name": hq_name,
                "upgrade": upgrade_type,
                "prestige_cost": _jsonable(getattr(option, "prestige_cost", None)),
                "action": _jsonable(getattr(option, "action", None)),
                "cp_cost": _jsonable(getattr(option, "cp_cost", None)),
                "max_cp": _jsonable(getattr(option, "max_cp", None)),
                "prestige_gain": _jsonable(getattr(option, "prestige_amount", None)),
            }
            context["hq_upgrades"].append(entry)
            add(
                "hq_upgrades",
                {"kind": "hq_upgrade", **entry},
                "hq_upgrade",
                hid,
                upgrade_type,
            )

    enroute = _enroute_inventory(app, view)
    context["enroute_hqs"] = enroute["hqs"]
    context["enroute_units"] = enroute["units"]
    context["enemy_enroute_hqs"] = enroute["enemy_hqs"]
    context["enemy_enroute_units"] = enroute["enemy_units"]
    for entry in enroute["hqs"]:
        if not entry["deployable_now"]:
            continue
        for position in entry["positions"]:
            add(
                "enroute_hqs",
                {
                    "kind": "enroute_hq",
                    "hq_id": int(entry["id"]),
                    "to": list(position),
                    "name": entry["name"],
                    "delay": entry["delay"],
                },
                "enroute_hq",
                int(entry["id"]),
                tuple(position),
            )
    for entry in enroute["units"]:
        if not entry["deployable_now"]:
            continue
        for position in entry["positions"]:
            add(
                "enroute_units",
                {
                    "kind": "enroute_unit",
                    "unit_id": int(entry["id"]),
                    "to": list(position),
                    "name": entry["name"],
                    "delay": entry["delay"],
                },
                "enroute_unit",
                int(entry["id"]),
                tuple(position),
            )

    return internal, sorted(set(unsupported)), context


def _special_match(app: Any, view: Any, action: dict[str, Any]) -> dict[str, Any]:
    kind = str(action.get("kind", ""))
    lookup = _normalise_special_lookup(kind, action)
    internal, _unsupported, _context = _special_internal_options(app, view)
    matches = []
    for item in internal:
        public = item["public"]
        if public.get("kind") != kind:
            continue
        if all(public.get(field) == value for field, value in lookup.items() if field != "kind"):
            matches.append(item)
    if not matches:
        raise DomainError(
            "illegal_action",
            f"The strategic action {kind!r} with those arguments is not currently legal.",
            {"action": lookup},
        )
    return matches[0]


def _special_explanation(kind: str, public: dict[str, Any]) -> str:
    if kind in {"air_attack", "saturation_strike", "flying_artillery", "naval_bombardment"}:
        article = "An" if kind == "air_attack" else "A"
        return f"{article} {kind.replace('_', ' ')} mission will hit enemy unit {public.get('target_id')}; its exact result is resolved by the game."
    if kind == "air_supply":
        return f"An air-supply mission will attempt to resupply friendly unit {public.get('unit_id')}."
    if kind == "long_range_recon":
        return f"Long-range reconnaissance will reveal the area around {public.get('to')}."
    if kind == "precision_bombing":
        target = public.get("uv") if public.get("uv") is not None else public.get("uvt")
        return f"Precision bombing will target the bridge or supply hub at {target}."
    if kind in {"naval_landing", "para_drop"}:
        return f"This mission will move unit {public.get('unit_id')} to {public.get('to')} using a prepositioned {kind.replace('_', ' ')} asset."
    if kind == "enroute_hq":
        return f"Deploy the waiting headquarters {public.get('hq_id')} ({public.get('name')}) onto the map at {public.get('to')}."
    if kind == "enroute_unit":
        return f"Deploy the waiting unit {public.get('unit_id')} ({public.get('name')}) onto the map at {public.get('to')}."
    if kind == "deploy_truck":
        return f"Add one supply truck from the available pool as a supply hub at {public.get('to')}."
    if kind == "reorg_truck":
        return f"Reorganize the supply hub at {public.get('to')} back into available trucks."
    if kind == "elite_store_deploy_to_unit":
        return f"Spend pooled elite replacements on unit {public.get('unit_id')} using option {public.get('fp_identifier')!r}."
    if kind == "hq_upgrade":
        return f"Apply the {public.get('upgrade')} upgrade to HQ {public.get('hq_id')}."
    if kind == "add_pending_card":
        return f"Choose the pending reward card {public.get('card_type')!r} and put it in hand slot {public.get('position')}."
    if kind == "naval_assault":
        return (
            f"The landing craft carrying unit {public.get('unit_id')} will assault "
            f"enemy unit {public.get('target_id')} from the sea at {public.get('to')}; "
            "the game resolves the combat normally."
        )
    if kind in {"tactical_para_drop", "tactical_naval_landing", "tactical_naval_in_fow", "tactical_naval_assault"}:
        return f"This card action ({kind}) will use the unit attached to card slot {public.get('card_position')} and resolve its movement or assault through the game rules."
    if kind == "play_card":
        return f"Play the card in slot {public.get('card_position')} to gain the theater-asset uses it grants."
    if kind == "recoup_card":
        return f"Recoup the card in slot {public.get('card_position')} for its prestige refund."
    if kind == "change_card_position":
        return f"Move the card from slot {public.get('from_position')} to empty slot {public.get('to_position')}."
    if kind in {"card_truck", "power_hq"}:
        return f"Use the card in slot {public.get('card_position')} on HQ {public.get('hq_id')}."
    if kind in {"card_elite_store", "card_espionage", "card_arty_prep"}:
        return f"Use the card in slot {public.get('card_position')} with its immediate effect."
    if kind == "card_sabotage":
        target = public.get("uv") if public.get("uv") is not None else public.get("uvt")
        return f"Use the sabotage card in slot {public.get('card_position')} against the bridge or supply hub at {target}."
    return f"Strategic action {kind} is legal in the current state."


def _group_special_options(internal: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    groups: dict[str, list[dict[str, Any]]] = {
        "theater_assets": [],
        "cards": [],
        "prepositioned": [],
        "security_unit": [],
        "enroute_hqs": [],
        "enroute_units": [],
    }
    for item in internal:
        groups.setdefault(str(item.get("group", "theater_assets")), []).append(item["public"])
    return groups


def get_strategic_options(
    app: Any,
    seat: str,
    *,
    kind: Any = None,
    group: Any = None,
    offset: Any = 0,
    limit: Any = None,
) -> dict[str, Any]:
    """Return currently legal special actions, optionally narrowed and paged."""
    kind_value, group_value, offset_value, limit_value = _normalise_option_selection(
        kind, group, offset, limit
    )
    ctrl, view = _require_agent_turn(app, seat)
    internal, unsupported, context = _special_internal_options(app, view)
    groups = _group_special_options(internal)
    # Security-unit options are built by HQ helpers; merge them into the same call.
    try:
        for hq in _direct_hqs(view):
            hq_options, _hq_unsupported = _hq_internal_options(view, int(hq.id))
            for item in hq_options:
                if item["public"].get("kind") == "security_unit":
                    groups["security_unit"].append(item["public"])
    except Exception:
        pass
    # Undo is a native UI command rather than a play_game_action() record.  It
    # is available exactly when the live UI proxy's native undo stack is
    # non-empty.  Do not inspect the private read view's stack: actions were
    # executed through the UI proxy, so that is where native history lives.
    try:
        undo_available = bool(ctrl.game_proxy.undo_possible())
    except Exception:
        undo_available = False
    try:
        supply_network = _supply_network_snapshot(view)
    except Exception as exc:
        supply_network = {"error": f"{type(exc).__name__}: {exc}"}
    if undo_available:
        groups.setdefault("undo", []).append(
            {
                "kind": "undo",
                "explanation": "Undo the most recent undoable action, using the game's native Undo button behavior.",
            }
        )
    for values in groups.values():
        for option in values:
            _issue_option_id(view, seat, option)
    # Group names and action kinds are different namespaces.  They used to
    # share one dictionary, so e.g. "undo" (group and kind) was counted twice.
    # Count actual option rows separately for each namespace.
    group_counts: dict[str, int] = {key: len(values) for key, values in groups.items()}
    counts_by_kind: dict[str, int] = {}
    all_option_rows = [
        (group_name, option)
        for group_name, values in groups.items()
        for option in values
    ]
    for _group_name, option in all_option_rows:
        opt_kind = str(option.get("kind", ""))
        counts_by_kind[opt_kind] = counts_by_kind.get(opt_kind, 0) + 1
    if group_value is not None and group_value not in groups:
        raise DomainError(
            "invalid_argument",
            f"group {group_value!r} is not currently available; choose one of {sorted(groups)}.",
        )
    if kind_value is not None and kind_value not in counts_by_kind:
        raise DomainError(
            "invalid_argument",
            f"kind {kind_value!r} is not currently available; choose one of {sorted(counts_by_kind)}.",
        )
    matched = [
        (group_name, option)
        for group_name, option in all_option_rows
        if (group_value is None or group_name == group_value)
        and (kind_value is None or str(option.get("kind", "")) == kind_value)
    ]
    page = (
        matched[offset_value:offset_value + limit_value]
        if limit_value is not None
        else matched[offset_value:]
    )
    end = offset_value + len(page)
    next_offset = end if end < len(matched) else None
    paged_groups: dict[str, list[dict[str, Any]]] = {
        group_name: []
        for group_name in groups
        if group_value is None or group_name == group_value
    }
    returned_by_kind: dict[str, int] = {}
    for group_name, option in page:
        paged_groups.setdefault(group_name, []).append(option)
        option_kind = str(option.get("kind", ""))
        returned_by_kind[option_kind] = returned_by_kind.get(option_kind, 0) + 1
    return {
        "revision": _revision(view),
        "theater_assets": context["theater_assets"],
        "cards_in_hand": context["cards_in_hand"],
        "card_store": context["card_store"],
        "prepositioned_assets": context["prepositioned_assets"],
        "enroute_hqs": context["enroute_hqs"],
        "enroute_units": context["enroute_units"],
        "enemy_enroute_hqs": context["enemy_enroute_hqs"],
        "enemy_enroute_units": context["enemy_enroute_units"],
        "logistics": context["logistics"],
        "supply_network": supply_network,
        "pending_cards": context["pending_cards"],
        "hq_upgrades": context["hq_upgrades"],
        "options": paged_groups,
        "option_counts": group_counts,
        "option_counts_by_group": group_counts,
        "option_counts_by_kind": counts_by_kind,
        "total_option_count": len(matched) if (kind_value or group_value) else len(all_option_rows),
        "matching_option_count": len(matched),
        "returned_option_count": len(page),
        "has_more": next_offset is not None,
        "next_offset": next_offset,
        "filters": {
            "kind": kind_value,
            "group": group_value,
            "offset": offset_value,
            "limit": limit_value,
        },
        "returned_option_counts_by_kind": returned_by_kind,
        "undo_available": undo_available,
        "unsupported": unsupported,
        "note": (
            "Illegal choices are omitted. Options are snapshots bound to revision; "
            "pass one action unchanged to uoc2_preview_action/uoc2_execute_action/uoc2_execute_plan."
        ),
        "filter_hint": (
            "If this response is large, pass group or kind (option_counts_by_kind gives "
            "cardinalities), and use offset/limit to page; has_more/next_offset resume the same snapshot."
        ),
    }


def _unit_move_match(
    view: Any, unit_id: int, to: Any, *, ext: bool = True
) -> tuple[Any, tuple[int, int], Any]:
    unit = view.get_unit(unit_id)
    if unit is None or unit.faction != view.view_faction:
        raise DomainError("unit_not_found", f"Friendly unit {unit_id} is not visible.")
    try:
        if not bool(view.is_unit_actionable(unit_id, True)):
            raise DomainError("illegal_action", f"Unit {unit_id} has no movement points or actions remaining.")
    except DomainError:
        raise
    except Exception as exc:
        raise DomainError("illegal_action", f"Could not check whether unit {unit_id} can act.") from exc
    destination = _edge_uv(to)
    try:
        occupied = bool(view.has_unit_at_uv(destination))
    except Exception:
        occupied = False
    if occupied:
        raise DomainError(
            "illegal_action",
            f"A unit already occupies {list(destination)}; choose a different destination or attack it.",
            {"action": {"kind": "move", "unit_id": int(unit_id), "to": list(destination)}},
        )
    routes = _move_routes(view, int(unit_id), bool(ext))
    if routes is None:
        raise DomainError(
            "illegal_action",
            f"Native {('extended' if ext else 'normal')} movement routes are unavailable for unit {unit_id}.",
            {"action": {"kind": "move", "unit_id": int(unit_id), "to": list(destination), "ext": bool(ext)}},
        )
    if route_missing := (routes.get(destination) is None or routes.route_to(destination) is None):
        raise DomainError(
            "illegal_action",
            f"Unit {unit_id} cannot reach {list(destination)} with its remaining movement "
            f"in {'extended' if ext else 'normal'} mode.",
            {"action": {"kind": "move", "unit_id": int(unit_id), "to": list(destination), "ext": bool(ext)}},
        )
    del route_missing
    node = routes.get(destination)
    route = routes.route_to(destination)
    return unit, destination, (route, node)


def _quick_combat_previews(app: Any, view: Any, combats: Any) -> list[dict[str, Any]]:
    """Only the target/loss/suppression quick forecast the native arrow shows."""
    enemies_by_uv = {
        _edge_uv(enemy.uv): enemy for enemy in _visible_enemies(view)
    }
    previews: list[dict[str, Any]] = []
    for pair in combats or []:
        try:
            target_uv, odds = pair
            uv = _edge_uv(target_uv)
            summary = _combat_summary(app, odds, view)
        except Exception:
            continue
        enemy = enemies_by_uv.get(uv)
        previews.append(
            {
                "target_uv": list(uv),
                "target_id": int(enemy.id) if enemy is not None else None,
                "target_name": _loc(app, getattr(enemy, "name_brief", None)) if enemy is not None else None,
                **({"naval_defense": summary["naval_defense"]} if summary.get("naval_defense") else {}),
                "own_losses": summary.get("att_killed"),
                "own_suppressed": summary.get("att_suppressed"),
                "target_losses": summary.get("dfe_killed"),
                "target_suppressed": summary.get("dfe_suppressed"),
            }
        )
    return previews


def _native_move_prediction(
    app: Any,
    view: Any,
    unit: Any,
    unit_id: int,
    destination: tuple[int, int],
    route: Any,
    node: Any,
    ext: bool,
) -> dict[str, Any]:
    """Reuse Game.route_to_data for MP, AP, undo hint and adjacent forecasts."""
    fn = getattr(view, "route_to_data", None)
    if not callable(fn):
        fn = getattr(getattr(view, "_game", None), "route_to_data", None)
    native: Any = None
    error: str | None = None
    if callable(fn):
        try:
            try:
                native = fn(int(unit_id), list(route), bool(ext))
            except TypeError:
                native = fn(int(unit_id), list(route), ext=bool(ext))
        except Exception as exc:
            error = f"{type(exc).__name__}: {exc}"
    else:
        error = "native route_to_data is unavailable on this view"
    unit_ap = getattr(unit, "ap", None)
    prediction: dict[str, Any] = {
        "kind": "move",
        "unit_id": int(unit_id),
        "to": list(destination),
        "route": _jsonable(route),
        "route_mode": "extended" if ext else "normal",
        "ext": bool(ext),
        "preview_available": native is not None,
        "mp_before": _jsonable(unit.mp),
        "mp_after": _jsonable(getattr(native, "mp", None) if native is not None else node.mp),
        "action_points_before": _jsonable(unit_ap),
        "action_points_before_state": _ap_state_label(unit_ap),
        "action_points_before_native_state": _ap_native_state_label(unit_ap),
        "action_points_after": None,
        "action_points_after_state": None,
        "action_points_after_native_state": None,
    }
    if native is not None:
        ap_value = getattr(native, "ap", None)
        try:
            ap_code: int | None = int(ap_value)
        except (TypeError, ValueError):
            ap_code = None
        ap_after_state = _ap_state_label(ap_value)
        prediction.update(
            {
                "route": _jsonable(getattr(native, "route", route)),
                "action_points_after": ap_code if ap_code is not None else _jsonable(ap_value),
                "action_points_after_state": ap_after_state,
                "action_points_after_native_state": _ap_native_state_label(ap_value),
                "undoable": _jsonable(getattr(native, "undoable", None)),
                "adjacent_attack_previews": _quick_combat_previews(
                    app, view, getattr(native, "combats", None)
                ),
                "attack_forecast_available_after_move": (
                    ap_after_state in {"available", "locked"}
                    if ap_after_state is not None
                    else None
                ),
            }
        )
    else:
        prediction.update(
            {
                "action_points_after": None,
                "action_points_after_state": None,
                "undoable": None,
                "adjacent_attack_previews": [],
                "attack_forecast_available_after_move": None,
                "preview_error": error or "unknown preview failure",
            }
        )
    prediction.update(_preview_support(view, unit, destination))
    prediction["revision"] = _revision(view)
    return prediction


def preview_action(app: Any, seat: str, action: dict[str, Any]) -> dict[str, Any]:
    ctrl, view = _require_agent_turn(app, seat)
    if not isinstance(action, dict):
        raise DomainError("invalid_argument", "action must be an object containing an option_id or kind and its arguments.")
    action = _resolve_option_reference(view, seat, action)
    kind = str(action.get("kind", ""))
    if kind == "set_trucks":
        return _preview_set_trucks(view, action)
    if kind == "undo":
        try:
            possible = bool(ctrl.game_proxy.undo_possible())
        except Exception:
            possible = False
        if not possible:
            raise DomainError(
                "illegal_action",
                "There is no undoable action on the native undo stack.",
                {"action": {"kind": "undo"}},
            )
        return {
            "legal": True,
            "kind": "undo",
            "explanation": (
                "Undo the most recent undoable action. The game applies its own "
                "combat/fog-of-war undo restrictions."
            ),
            "revision": _revision(view),
        }
    if kind == "move":
        if "unit_id" not in action or "to" not in action:
            raise DomainError("invalid_argument", "move requires unit_id and to.")
        uid = int(action["unit_id"])
        ext = _move_ext(action)
        unit, destination, (route, node) = _unit_move_match(view, uid, action["to"], ext=ext)
        prediction = _native_move_prediction(app, view, unit, uid, destination, route, node, ext)
        prediction.update({
            "legal": True,
            "distance": _jsonable(node.distance),
            "route_length": _jsonable(node.route_length),
            "explanation": (
                f"Unit {uid} can reach {list(destination)} in {prediction['route_mode']} mode using "
                f"{int(prediction['mp_before']) - int(prediction['mp_after'])} of "
                f"{int(prediction['mp_before'])} movement points; it will have "
                f"{int(prediction['mp_after'])} movement points left"
                + (
                    f", AP state {prediction['action_points_after_state']}, "
                    f"undoable={prediction.get('undoable')}."
                    if prediction.get("preview_available")
                    else "; native AP/undoable forecast unavailable."
                )
            ),
        })
        return prediction
    if kind == "combat":
        if "unit_id" not in action or "target_id" not in action:
            raise DomainError("invalid_argument", "combat requires unit_id and target_id.")
        uid, target_id = int(action["unit_id"]), int(action["target_id"])
        unit, enemy = view.get_unit(uid), view.get_unit(target_id)
        if unit is None or unit.faction != view.view_faction:
            raise DomainError("unit_not_found", f"Friendly unit {uid} is not visible.")
        if enemy is None or enemy.faction == view.view_faction:
            raise DomainError("unit_not_found", f"Visible enemy unit {target_id} was not found.")
        if not bool(view.combat_possible(uid, target_id)):
            raise DomainError("illegal_action", f"Unit {uid} cannot currently attack unit {target_id}.")
        combat_summary = _combat_summary(app, view.combat_odds(uid, target_id), view)
        return {
            "legal": True,
            "kind": "combat",
            "unit_id": uid,
            "target_id": target_id,
            "odds": combat_summary,
            "explanation": _combat_forecast(combat_summary),
            "revision": _revision(view),
        }
    if kind in _HQ_ARG_FIELDS:
        item = _hq_match(app, view, action)
        public = item["public"]
        result = {
            "legal": True,
            **public,
            "revision": _revision(view),
        }
        if kind == "pindown":
            try:
                result["odds"] = _combat_summary(app, view.pindown_odds(public["unit_id"], public["target_id"]), view)
            except Exception:
                pass
        elif kind == "suppressive_fire":
            try:
                result["odds"] = _combat_summary(app, view.suppressive_fire_odds(public["unit_id"], public["target_id"]), view)
            except Exception:
                pass
        elif kind == "set_piece_attack":
            try:
                result["odds"] = _combat_summary(app, view.set_piece_attack_odds(public["unit_id"], public["target_id"]), view)
            except Exception:
                pass
        elif kind == "assault_crossing":
            try:
                result["odds"] = _combat_summary(app, view.assault_crossing_odds(public["unit_id"], public["target_id"]), view)
            except Exception:
                pass
        if "odds" in result:
            result["explanation"] = _combat_forecast(result["odds"])
        return result
    if kind in _GLOBAL_ARG_FIELDS:
        item = _special_match(app, view, action)
        public = item["public"]
        result = {
            "legal": True,
            **public,
            "explanation": _special_explanation(kind, public),
            "revision": _revision(view),
        }
        if kind == "naval_assault":
            try:
                odds = _combat_summary(app, view.naval_assault_odds(public["unit_id"], public["target_id"]), view)
            except Exception as exc:
                raise DomainError(
                    "illegal_action",
                    f"The game's naval-assault forecast rejected this target: {exc}",
                    {"action": {"kind": kind, "unit_id": public["unit_id"], "target_id": public["target_id"]}},
                ) from exc
            result["odds"] = odds
            result["explanation"] = _combat_forecast(odds)
        elif kind in {"para_drop", "tactical_para_drop", "tactical_naval_assault"}:
            result.update(_landing_preview(app, view, public))
        return result
    raise DomainError("unsupported_action", f"Unsupported action kind: {kind!r}")


def _combat_losses(record: dict[str, Any]) -> dict[str, Any]:
    """Mirror the game's HQ loss accounting. Removed steps include stragglers."""
    losses = {}
    for prefix, side in (("att_", "attacker"), ("dfe_", "defender"), ("", "target")):
        lost = record.get(prefix + "killed")
        suppressed = record.get(prefix + "suppressed")
        if lost is None and suppressed is None:
            continue
        stragglers = record.get(prefix + "stragglers")
        kia = None
        if lost == 0:
            kia = 0
        elif isinstance(lost, int) and isinstance(stragglers, int) and 0 <= stragglers <= lost:
            kia = lost - stragglers
        losses[side] = {
            "unit_id": record.get(prefix + "id" if prefix else "dfe_id"),
            "steps_removed": lost, "kia": kia, "stragglers": stragglers,
            "temporarily_suppressed": suppressed,
        }
    return losses


def _unit_state(unit: Any) -> dict[str, Any]:
    return {
        "uv": _jsonable(unit.uv),
        "steps": int(unit.act_st),
        "steps_suppressed": int(unit.sup_st),
        "movement_remaining": int(unit.mp),
        "action_points": _jsonable(getattr(unit, "ap", None)),
        "action_points_state": _ap_state_label(getattr(unit, "ap", None)),
        "hq_defense": _jsonable(getattr(unit, "hq_defense", None)),
        "entrenchment": int(unit.entr),
        "in_supply": bool(unit.in_supply_standard),
        "in_hq_range": bool(unit.in_hq_range),
    }


def _state_diff(before: dict[str, Any] | None, after: dict[str, Any]) -> dict[str, Any]:
    if before is None:
        return {"now_visible": after}
    changed = {}
    for key, new_value in after.items():
        old_value = before.get(key)
        if old_value != new_value:
            changed[key] = {"from": old_value, "to": new_value}
    return changed


def _normalise_route_points(raw: Any) -> list[list[int]]:
    points: list[list[int]] = []
    for point in raw or []:
        if isinstance(point, str):
            try:
                point = ast.literal_eval(point)
            except (ValueError, SyntaxError, MemoryError):
                continue
        try:
            points.append([int(point[0]), int(point[1])])
        except (TypeError, ValueError, IndexError):
            continue
    return points


def _fog_safe_retreat_route(route: Any, fow: Any) -> tuple[list[list[int]] | None, dict[str, Any]]:
    """Mirror native GameAction._retreat_visible_route for live receipts.

    The native helper returns the whole route if the endpoint is visible,
    otherwise route[:i+1] through the first obscured tile.  This mirrors that
    exact boundary (the endpoint may be an intel marker).  If the viewer
    predicate is missing or fails, fail closed instead of assuming hidden
    segments are public.
    """
    points = _normalise_route_points(route)
    if not points:
        return None, {"retreat_route_redacted": False}
    if not callable(fow):
        return None, {
            "retreat_route_redacted": True,
            "retreat_route_visibility": "unavailable_fail_closed",
        }
    try:
        if not bool(fow(tuple(points[-1]))):
            return points, {"retreat_route_redacted": False}
        for index, point in enumerate(points):
            if bool(fow(tuple(point))):
                return points[: index + 1], {
                    "retreat_route_redacted": True,
                    "retreat_route_visibility": "native_prefix_through_first_obscured_tile",
                }
    except Exception:
        return None, {
            "retreat_route_redacted": True,
            "retreat_route_visibility": "probe_error_fail_closed",
        }
    return points, {"retreat_route_redacted": False}


def _redact_live_retreat_route(raw: dict[str, Any], view: Any) -> None:
    # Never forward a count of obscured remaining steps.  The returned visible
    # prefix and a generic redaction marker are enough to describe fairness.
    raw.pop("retreat_route_hidden_steps", None)
    if raw.get("retreat_route") is None:
        return
    safe, metadata = _fog_safe_retreat_route(raw.get("retreat_route"), _viewer_fow_predicate(view))
    raw["retreat_route"] = safe
    raw.update(metadata)


def _intel_marker_identity(marker: Any) -> str:
    return json.dumps(marker, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def semantic_events(result: dict[str, Any]) -> list[dict[str, Any]]:
    """Turn an execute_action result into short events for incremental memory."""
    action_type = str(result.get("action_type") or "")
    record = result.get("action_record") or {}
    changed_units = result.get("changed_units") or []
    names = {
        int(item["id"]): item.get("name")
        for item in changed_units
        if isinstance(item, dict) and "id" in item
    }
    events: list[dict[str, Any]] = []
    if action_type == "undo":
        undone_type = record.get("undone_action_type") or "action"
        events.append(
            {
                "type": "undo",
                "undone_action_type": undone_type,
                "summary": f"Undid the most recent undoable action ({undone_type}).",
            }
        )
        return events
    if action_type == "move":
        uid = record.get("unit_id")
        route = record.get("route") or []
        changed = next(
            (item for item in changed_units if int(item.get("id", -1)) == int(uid or -1)),
            {},
        )
        movement = (changed.get("changes") or {}).get("movement_remaining") or {}
        if route:
            summary = f"Unit {uid} moved from {route[0]} to {route[-1]}"
            if movement:
                summary += f" (movement points {movement.get('from')}→{movement.get('to')})"
            if uid in (result.get("left_hq_range_unit_ids") or []):
                summary += " and left HQ range"
            events.append(
                {
                    "type": "move",
                    "unit_id": uid,
                    "name": names.get(uid),
                    "from": route[0],
                    "to": route[-1],
                    "movement_points": movement or None,
                    "summary": summary + ".",
                }
            )
    elif action_type == "combat":
        attacker = record.get("att_id")
        defender = record.get("dfe_id")
        outcome = {
            key: record.get(key)
            for key in (
                "att_killed",
                "att_suppressed",
                "dfe_killed",
                "dfe_suppressed",
                "overrun",
                "retreat",
                "destr",
                "att_stragglers",
                "dfe_stragglers",
                "att_xp",
                "dfe_xp",
            )
            if key in record
        }
        breakdown = result.get("combat_losses") or _combat_losses(record)

        def describe_losses(side: str, label: str) -> str:
            data = breakdown.get(side, {})
            description = f"{label} losses {data.get('steps_removed', 0)} steps"
            if data.get("steps_removed") and data.get("kia") is not None:
                description += f" ({data['kia']} KIA, {data['stragglers']} stragglers)"
            return description + f", {label} suppressed {data.get('temporarily_suppressed', 0)}"

        summary = (
            f"Unit {attacker} attacked unit {defender}: "
            f"{describe_losses('defender', 'enemy')}. {describe_losses('attacker', 'own')}. "
            f"Retreat={bool(outcome.get('retreat'))}"
        )
        events.append(
            {
                "type": "combat",
                "attacker_id": attacker,
                "defender_id": defender,
                "target_name": names.get(defender),
                "outcome": outcome,
                "combat_losses": breakdown,
                "summary": summary + ".",
            }
        )
    elif action_type in {
        "air_attack",
        "saturation_strike",
        "flying_artillery",
        "naval_bombardment",
    }:
        target_id = record.get("dfe_id")
        outcome = {
            key: record.get(key)
            for key in ("killed", "suppressed", "stragglers", "destr")
            if key in record
        }
        summary = f"{action_type.replace('_', ' ').capitalize()} struck enemy unit {target_id}"
        if outcome:
            summary += ": " + ", ".join(f"{key}={value}" for key, value in outcome.items())
        target_info = result.get("target") or {}
        if target_info and not target_info.get("observed_state_change"):
            outcome_text = ", ".join(f"{key}={value}" for key, value in outcome.items())
            if target_info.get("native_outcome_nonzero"):
                summary = (
                    f"{action_type.replace('_', ' ').capitalize()} on enemy unit {target_id}: "
                    f"native record reported {outcome_text}, but no visible target state change "
                    "was observed in the before/after unit state."
                )
            else:
                summary = (
                    f"{action_type.replace('_', ' ').capitalize()} on enemy unit {target_id}: "
                    f"native outcome was all zero ({outcome_text}); no visible target state "
                    "changed. A legal strike can roll no effect."
                )
        events.append(
            {
                "type": "theater_asset",
                "asset": action_type,
                "target_id": target_id,
                "target_name": (
                    names.get(target_id)
                    or result.get("target_name")
                    or (result.get("target") or {}).get("name")
                )
                if target_id is not None
                else None,
                "outcome": outcome,
                "native_outcome_nonzero": bool(
                    result.get("target", {}).get("native_outcome_nonzero", any(bool(v) for v in outcome.values()))
                ),
                "observed_state_change": bool(
                    result.get("target", {}).get("observed_state_change", bool(changed_units))
                ),
                "observed_effect": bool(result.get("observed_effect", bool(changed_units))),
                "effect_consistency": (result.get("target") or {}).get("effect_consistency"),
                "summary": summary + ".",
            }
        )
    elif action_type == "long_range_recon":
        events.append(
            {
                "type": "theater_asset",
                "asset": action_type,
                "uv": _jsonable(record.get("uv")),
                "summary": f"Long-range reconnaissance covered {_jsonable(record.get('uv'))}.",
            }
        )
    elif action_type == "air_supply":
        uid = record.get("unit_id")
        events.append(
            {
                "type": "theater_asset",
                "asset": action_type,
                "unit_id": uid,
                "summary": f"Air supply was attempted for unit {uid}.",
            }
        )
    elif action_type in {
        "tactical_para_drop",
        "tactical_naval_landing",
        "tactical_naval_in_fow",
        "tactical_naval_assault",
        "para_drop",
        "naval_landing",
        "naval_assault",
        "precision_bombing",
        "play_card",
        "recoup_card",
        "change_card_position",
        "card_truck",
        "power_hq",
        "card_elite_store",
        "card_espionage",
        "card_arty_prep",
        "card_sabotage",
        "sabotage",
        "elite_store",
        "espionage",
        "arty_prep",
        "truck",
    }:
        details = {
            key: _jsonable(record.get(key))
            for key in (
                "hq_id",
                "unit_id",
                "dfe_id",
                "att_id",
                "uv",
                "uvt",
                "card_position",
                "position",
                "to_position",
                "from_position",
                "theater_asset",
            )
            if key in record
        }
        is_card = action_type.startswith("card_") or action_type in {
            "play_card",
            "recoup_card",
            "change_card_position",
            "power_hq",
            "sabotage",
            "elite_store",
            "espionage",
            "arty_prep",
            "truck",
        }
        events.append(
            {
                "type": "card_action" if is_card else "special_action",
                "action_type": action_type,
                "details": details,
                "summary": f"Action {action_type} completed" + (f" ({details})" if details else "") + ".",
            }
        )
    else:
        details = {
            key: record.get(key)
            for key in ("hq_id", "unit_id", "to_unit_id", "fp_identifier", "uv", "uvt", "steps", "nationality")
            if key in record
        }
        summary = f"Action {action_type} completed"
        if details.get("hq_id") is not None:
            summary += f" by HQ {details['hq_id']}"
        if details.get("unit_id") is not None:
            summary += f" for unit {details['unit_id']}"
        if details.get("to_unit_id") is not None:
            summary += f" to unit {details['to_unit_id']}"
        if "steps" in details:
            summary += f" ({details['steps']} step{'s' if details['steps'] != 1 else ''})"
        events.append(
            {
                "type": "hq_action" if "hq_id" in record else "action",
                "action_type": action_type,
                "details": details,
                "summary": summary + ".",
            }
        )
    for key, change in (("captured_objectives", "captured"), ("freed_objectives", "freed")):
        for objective_id in record.get(key) or []:
            events.append(
                {
                    "type": "objective",
                    "objective_id": objective_id,
                    "change": change,
                    "summary": f"Objective {objective_id} was {change}.",
                }
            )
    return events


_CARD_POSITION_ANIMATION_TYPES = {
    "tactical_para_drop",
    "tactical_naval_assault",
    "tactical_naval_in_fow",
}

# spectator.py keeps local inspection separate from the native selection
# object used by faceoffs. Play each action through the native controller.
_NATIVE_ANIMATION_REPLAY_ENABLED = True


def _start_native_action_animation(
    ctrl: Any,
    action_record: Any,
    changes: Any,
    public_action: dict[str, Any] | None,
    *,
    enabled: bool | None = None,
) -> dict[str, Any]:
    """Replay the action through the game's own AI-observer animation path.

    This only changes presentation state (camera, billboards, animations and
    the controller's animation lock). The rule action has already been applied
    through play_game_action. Failures are reported to the caller rather than
    turning an already successful game action into an MCP error.
    """
    action_type = str(getattr(action_record, "ar_type", ""))
    if enabled is None:
        enabled = _NATIVE_ANIMATION_REPLAY_ENABLED
    if not enabled:
        return {
            "played": False,
            "native_animation": action_type,
            "reason": "native replay quarantined after active-player UI crash; rules action remains applied",
        }
    try:
        view = getattr(ctrl, "view", None)
        if action_type in _CARD_POSITION_ANIMATION_TYPES:
            card_position = (public_action or {}).get("card_position")
            func = getattr(view, f"play_{action_type}_anm", None)
            if func is None:
                return {"played": False, "native_animation": action_type, "reason": "no native animation function"}
            if card_position is None:
                return {"played": False, "native_animation": action_type, "reason": "missing card_position"}
            duration = func(action_record, changes, card_position=int(card_position))
            return {
                "played": True,
                "native_animation": action_type,
                "duration_ms": _jsonable(duration),
            }
        play_action = getattr(ctrl, "_play_action_animation", None)
        if play_action is None:
            return {"played": False, "native_animation": action_type, "reason": "native observer animation unavailable"}
        wait, callback = play_action(action_record, changes, ctrl.game_proxy)
        ctrl._switch_state(".animation", wait=wait, anm_callback=callback)
        return {
            "played": True,
            "native_animation": action_type,
            "wait_ms": _jsonable(wait),
        }
    except Exception as exc:
        return {
            "played": False,
            "native_animation": action_type,
            "error": f"{type(exc).__name__}: {exc}",
        }


def _execute_and_summarise(
    app: Any,
    ctrl: Any,
    view: Any,
    action_func: Any,
    *args: Any,
    animation_action: dict[str, Any] | None = None,
    requested_action: dict[str, Any] | None = None,
    planned_move: dict[str, Any] | None = None,
    **kwargs: Any,
) -> dict[str, Any]:
    before = {int(unit.id): _unit_state(unit) for unit in view.get_visible_units()}
    before_names = {int(unit.id): _loc(app, unit.name_brief) for unit in view.get_visible_units()}
    before_factions = {int(unit.id): str(unit.faction) for unit in view.get_visible_units()}
    before_hqs = {
        int(hq.id): {"command_points": int(hq.cp), "uv": _jsonable(hq.uv)}
        for hq in view.get_visible_hqs()
    }
    before_intel: list[Any] = []
    try:
        before_intel = _public_intel_markers(view.get_intel_markers(False))
    except Exception:
        before_intel = []
    result = ctrl.play_game_action(action_func, *args, **kwargs)
    if not isinstance(result, tuple) or len(result) != 2:
        raise DomainError("action_result_error", "The game's action dispatcher returned an unexpected result.")
    action_record, changes = result
    after_view = _view(ctrl.game_proxy, view.view_faction)
    changed = []
    after_ids: set[int] = set()
    after_states: dict[int, dict[str, Any]] = {}
    after_names: dict[int, str | None] = {}
    for unit in after_view.get_visible_units():
        uid = int(unit.id)
        after_ids.add(uid)
        current = _unit_state(unit)
        after_states[uid] = current
        after_names[uid] = _loc(app, unit.name_brief)
        if before.get(uid) != current:
            changed.append(
                {
                    "id": uid,
                    "name": _loc(app, unit.name_brief),
                    "faction": str(unit.faction),
                    "changes": _state_diff(before.get(uid), current),
                }
            )
    for uid, old_state in before.items():
        if uid not in after_ids:
            changed.append(
                {
                    "id": uid,
                    "name": before_names.get(uid),
                    "faction": before_factions.get(uid),
                    "removed_from_view_after_action": True,
                }
            )
    hq_changes = []
    for hq in _direct_hqs(after_view):
        hid = int(hq.id)
        current = {"command_points": int(hq.cp), "uv": _jsonable(hq.uv)}
        if before_hqs.get(hid) != current:
            hq_changes.append(
                {
                    "id": hid,
                    "name": _loc(app, hq.name_brief),
                    "changes": _state_diff(before_hqs.get(hid), current),
                }
            )
    action_type_value = str(getattr(action_record, "ar_type", type(action_record).__name__))
    after_intel: list[Any] = []
    try:
        after_intel = _public_intel_markers(after_view.get_intel_markers(False))
    except Exception:
        after_intel = []
    before_intel_keys = {_intel_marker_identity(item) for item in before_intel}
    after_intel_keys = {_intel_marker_identity(item) for item in after_intel}
    intel_new = [
        item for item in after_intel if _intel_marker_identity(item) not in before_intel_keys
    ]
    intel_gone = [
        item for item in before_intel if _intel_marker_identity(item) not in after_intel_keys
    ]
    target_payload: dict[str, Any] | None = None
    if action_type_value in {
        "air_attack",
        "saturation_strike",
        "flying_artillery",
        "naval_bombardment",
    } and getattr(action_record, "dfe_id", None) is not None:
        target_id = int(action_record.dfe_id)
        target_name = before_names.get(target_id) or after_names.get(target_id)
        before_state = before.get(target_id)
        after_state = after_states.get(target_id)
        native_outcome = {
            key: _jsonable(getattr(action_record, key, None))
            for key in ("killed", "suppressed", "stragglers", "destr")
            if hasattr(action_record, key)
        }
        native_nonzero = any(bool(value) for value in native_outcome.values())
        target_changed = target_id in before and before.get(target_id) != after_states.get(target_id)
        still_visible = target_id in after_states
        weather_at_target = None
        try:
            if isinstance(before_state, dict) and before_state.get("uv"):
                uv_target = tuple(int(v) for v in before_state["uv"])
                weather_raw = dict(view.get_weather_data() or {})
                weather_at_target = _jsonable(weather_raw.get(uv_target) or "dry")
        except Exception:
            pass
        if target_changed:
            consistency = "native_outcome_with_observed_target_change"
        elif native_nonzero:
            consistency = "native_nonzero_outcome_but_no_observed_target_state_change"
        else:
            consistency = "native_zero_outcome_no_observed_target_state_change"
        target_payload = {
            "unit_id": target_id,
            "name": target_name,
            "before": before_state,
            "after": after_state,
            "still_visible_after": still_visible,
            "observed_state_change": target_changed,
            "native_outcome": native_outcome,
            "native_outcome_nonzero": native_nonzero,
            "effect_consistency": consistency,
            "weather_at_target": weather_at_target,
            "attempt_recorded": True,
            "note": (
                "Native outcome fields are the game's actual roll; a legal strike may roll zero, "
                "so no unit-state change is a possible result. before/after are the observed "
                "visible target state around the action. If native_nonzero is true but "
                "observed_state_change is false, the game reported numbers that were not visible "
                "in the resulting unit state."
            ),
        }
    raw_action_record = (
        _jsonable(vars(action_record))
        if hasattr(action_record, "__dict__")
        else _jsonable(action_record)
    )
    raw_action_record = _decode_native_sequences(raw_action_record)
    if isinstance(raw_action_record, dict):
        _redact_live_retreat_route(raw_action_record, after_view)
    result_payload = {
        "action_type": action_type_value,
        "action_record": raw_action_record,
        "changed_units": changed,
        "changed_headquarters": hq_changes,
        "events": _jsonable(getattr(changes, "events", {}) or {}),
        "state_revision": _revision(after_view),
        "intel_marker_changes": {
            "new": intel_new,
            "no_longer_visible": intel_gone,
        },
    }
    if isinstance(raw_action_record, dict):
        if raw_action_record.get("naval_defensive_fire"):
            result_payload["naval_defense"] = _battle_support(after_view, raw_action_record["naval_defensive_fire"])
        losses = _combat_losses(raw_action_record)
        if losses:
            result_payload["combat_losses"] = losses
    left_range = [
        item["id"] for item in changed if item["faction"] == view.view_faction
        and item.get("changes", {}).get("in_hq_range") == {"from": True, "to": False}
    ]
    if left_range:
        result_payload["left_hq_range_unit_ids"] = left_range
    if action_type_value == "move":
        requested = requested_action or {}
        planned = planned_move or {}
        unit_id = int(getattr(action_record, "unit_id", requested.get("unit_id", 0)) or 0)
        before_unit = before.get(unit_id) or {}
        after_unit = after_states.get(unit_id) or {}
        actual_route = _normalise_route_points(
            raw_action_record.get("route") if isinstance(raw_action_record, dict) else None
        )
        actual_to = (
            actual_route[-1]
            if actual_route
            else (after_unit.get("uv") if after_unit.get("uv") is not None else None)
        )
        requested_to = (
            list(requested.get("to"))
            if requested.get("to") is not None
            else planned.get("to")
        )
        planned_mp = planned.get("mp_after")
        observed_mp = after_unit.get("movement_remaining")
        planned_ap = planned.get("action_points_after")
        observed_ap = after_unit.get("action_points")
        planned_ap_state = planned.get("action_points_after_state") or _ap_state_label(planned_ap)
        observed_ap_state = _ap_state_label(observed_ap)
        mp_matches = (
            int(planned_mp) == int(observed_mp)
            if planned_mp is not None and observed_mp is not None
            else None
        )
        ap_matches = (
            planned_ap_state == observed_ap_state
            if planned.get("preview_available")
            and planned_ap_state is not None
            and observed_ap_state is not None
            else None
        )
        raw_ap_matches = (
            int(planned_ap) == int(observed_ap)
            if isinstance(planned_ap, int) and isinstance(observed_ap, int)
            else None
        )
        result_payload["move_outcome"] = {
            "requested_action": requested or None,
            "requested_to": requested_to,
            "actual_to": actual_to,
            "reached_requested_destination": bool(
                requested_to is not None and actual_to is not None and list(actual_to) == list(requested_to)
            ),
            "stopped_short_of_requested_destination": bool(
                requested_to is not None and actual_to is not None and list(actual_to) != list(requested_to)
            ),
            "route_mode": planned.get("route_mode", "extended" if requested.get("ext", True) else "normal"),
            "planned_route": planned.get("route"),
            "actual_route": actual_route,
            "route_matches_plan": (
                actual_route == planned.get("route") if planned.get("route") is not None else None
            ),
            "planned_mp_after": planned_mp,
            "observed_mp_before": before_unit.get("movement_remaining"),
            "observed_mp_after": observed_mp,
            "movement_points_match_plan": mp_matches,
            "planned_action_points_after": planned_ap,
            "planned_action_points_after_state": planned_ap_state,
            "planned_action_points_after_native_state": planned.get(
                "action_points_after_native_state"
            ) or _ap_native_state_label(planned_ap),
            "observed_action_points_before": before_unit.get("action_points"),
            "observed_action_points_after": observed_ap,
            "observed_action_points_after_state": observed_ap_state,
            "observed_action_points_after_native_state": _ap_native_state_label(observed_ap),
            "action_points_raw_codes_match": raw_ap_matches,
            "action_points_match_plan": ap_matches,
            "action_points_comparison": "manual_state_not_raw_enum_code",
            "action_points_note": (
                "action_points/planned_action_points_after/observed_action_points_after are "
                "native enum codes, not counts. Native ap_none(0) and ap_conv(1) both mean "
                "expended; ap_conv records conversion to extra movement. The guard compares "
                "the manual states available/locked/expended, not the raw integer."
            ),
            "planned_undoable": planned.get("undoable"),
            "still_visible_after": unit_id in after_states,
        }
    if target_payload is not None:
        result_payload["target"] = target_payload
        result_payload["target_name"] = target_payload.get("name")
        result_payload["observed_effect"] = bool(changed or hq_changes)
        result_payload["outcome_note"] = (
            "Air/naval strike outcomes come from the native randomized result table. A legal attempt "
            "can produce all-zero kills/suppression; that is not an MCP decoding failure. The target "
            "name is resolved from the pre-action visible unit even when its state did not change."
        )
    events = semantic_events(result_payload)
    result_payload["summary"] = " ".join(str(event.get("summary", "")) for event in events).strip()
    # Serialise the rule result before playback: native animations can consume
    # or rewrite fields on the mutable changes object.
    result_payload["visualization"] = _start_native_action_animation(
        ctrl, action_record, changes, animation_action
    )
    return result_payload


def _execute_undo(app: Any, ctrl: Any, view: Any) -> dict[str, Any]:
    """Undo through the same native button handler a human uses.

    ``slot_undo`` performs GameProxy.undo(), reads undo_changes, rerenders the
    map, refreshes selections/sheets and updates the game bar.  Reimplementing
    only GameProxy.undo() would leave the visible UI stale.
    """
    before_units = {int(unit.id): _unit_state(unit) for unit in view.get_visible_units()}
    before_names = {int(unit.id): _loc(app, unit.name_brief) for unit in view.get_visible_units()}
    before_factions = {int(unit.id): str(unit.faction) for unit in view.get_visible_units()}
    before_hqs = {
        int(hq.id): {"command_points": int(hq.cp), "uv": _jsonable(hq.uv)}
        for hq in view.get_visible_hqs()
    }
    handler = getattr(ctrl, "slot_undo", None)
    if not callable(handler):
        raise DomainError(
            "undo_unavailable",
            "The native Undo button handler is not available on this controller.",
        )
    handler()
    after_view = _view(ctrl.game_proxy, view.view_faction)
    # GameProxy.undo leaves the popped Action object in undo_action_object.
    undone = getattr(ctrl.game_proxy, "undo_action_object", None)
    if undone is None:
        raise DomainError(
            "undo_unavailable",
            "The native Undo handler did not undo an action (it may be blocked by an active animation).",
        )
    undone_type = str(getattr(undone, "ar_type", "") or "unknown")
    changed: list[dict[str, Any]] = []
    after_ids: set[int] = set()
    for unit in after_view.get_visible_units():
        uid = int(unit.id)
        after_ids.add(uid)
        current = _unit_state(unit)
        if before_units.get(uid) != current:
            changed.append(
                {
                    "id": uid,
                    "name": _loc(app, unit.name_brief),
                    "faction": str(unit.faction),
                    "changes": _state_diff(before_units.get(uid), current),
                }
            )
    for uid, old_state in before_units.items():
        if uid not in after_ids:
            changed.append(
                {
                    "id": uid,
                    "name": before_names.get(uid),
                    "faction": before_factions.get(uid),
                    "removed_from_view_after_action": True,
                }
            )
    hq_changes: list[dict[str, Any]] = []
    for hq in _direct_hqs(after_view):
        hid = int(hq.id)
        current = {"command_points": int(hq.cp), "uv": _jsonable(hq.uv)}
        if before_hqs.get(hid) != current:
            hq_changes.append(
                {
                    "id": hid,
                    "name": _loc(app, hq.name_brief),
                    "changes": _state_diff(before_hqs.get(hid), current),
                }
            )
    result_payload: dict[str, Any] = {
        "action_type": "undo",
        "action_record": {
            "ar_type": "undo",
            "undone_action_type": undone_type,
            "undone_action_record": {
                "ar_type": undone_type,
                "ar_ord": _jsonable(getattr(undone, "ar_ord", None)),
            },
        },
        "changed_units": changed,
        "changed_headquarters": hq_changes,
        "events": {},
        "state_revision": _revision(after_view),
    }
    events = semantic_events(result_payload)
    result_payload["summary"] = " ".join(
        str(event.get("summary", "")) for event in events
    ).strip()
    result_payload["visualization"] = {
        "played": False,
        "native_animation": "undo",
        "reason": "native slot_undo already refreshed the game view; no separate observer replay",
    }
    return result_payload


def _execute_action_core(
    app: Any,
    seat: str,
    action: dict[str, Any],
    expected_revision: str | None = None,
) -> dict[str, Any]:
    ctrl, view = _require_agent_turn(app, seat)
    if not isinstance(action, dict):
        raise DomainError("invalid_argument", "action must be an object containing kind and its arguments.")
    revision = _revision(view)
    if expected_revision is not None and str(expected_revision) != revision:
        raise DomainError(
            "revision_conflict",
            "The game state changed since you read it. Re-read unit/HQ options before acting.",
            {"expected_revision": str(expected_revision), "current_revision": revision},
        )
    action = _resolve_option_reference(view, seat, action)
    kind = str(action.get("kind", ""))
    if kind == "set_trucks":
        pairs = _normalise_set_trucks(action)
        return _execute_and_summarise(
            app,
            ctrl,
            view,
            ctrl.game_proxy.action_set_trucks,
            [((int(uv[0]), int(uv[1])), int(delta)) for uv, delta in pairs],
        )
    if kind == "undo":
        try:
            possible = bool(ctrl.game_proxy.undo_possible())
        except Exception:
            possible = False
        if not possible:
            raise DomainError(
                "illegal_action",
                "There is no undoable action on the native undo stack.",
                {"action": {"kind": "undo"}},
            )
        return _execute_undo(app, ctrl, view)
    if kind == "move":
        if "unit_id" not in action or "to" not in action:
            raise DomainError("invalid_argument", "move requires unit_id and to.")
        uid = int(action["unit_id"])
        ext = _move_ext(action)
        unit, destination, (route, node) = _unit_move_match(view, uid, action["to"], ext=ext)
        del node
        normalized_move = {
            "kind": "move",
            "unit_id": uid,
            "to": list(destination),
            "ext": ext,
        }
        planned_move = preview_action(app, seat, normalized_move)
        return _execute_and_summarise(
            app,
            ctrl,
            view,
            ctrl.game_proxy.action_move,
            uid,
            route,
            requested_action=normalized_move,
            planned_move=planned_move,
        )
    if kind == "combat":
        if "unit_id" not in action or "target_id" not in action:
            raise DomainError("invalid_argument", "combat requires unit_id and target_id.")
        uid, target_id = int(action["unit_id"]), int(action["target_id"])
        unit, enemy = view.get_unit(uid), view.get_unit(target_id)
        if unit is None or unit.faction != view.view_faction:
            raise DomainError("unit_not_found", f"Friendly unit {uid} is not visible.")
        if enemy is None or enemy.faction == view.view_faction:
            raise DomainError("unit_not_found", f"Visible enemy unit {target_id} was not found.")
        if not bool(view.combat_possible(uid, target_id)):
            raise DomainError("illegal_action", f"Unit {uid} cannot currently attack unit {target_id}.")
        return _execute_and_summarise(app, ctrl, view, ctrl.game_proxy.action_combat, uid, target_id)
    if kind in _HQ_ARG_FIELDS:
        item = _hq_match(app, view, action)
        action_func = getattr(ctrl.game_proxy, item["fn_name"])
        return _execute_and_summarise(app, ctrl, view, action_func, *item["args"], **item.get("kwargs", {}))
    if kind in _GLOBAL_ARG_FIELDS:
        item = _special_match(app, view, action)
        action_func = getattr(ctrl.game_proxy, item["fn_name"])
        return _execute_and_summarise(
            app,
            ctrl,
            view,
            action_func,
            *item["args"],
            animation_action=item["public"],
            **item.get("kwargs", {}),
        )
    raise DomainError("unsupported_action", f"Unsupported action kind: {kind!r}")


def execute_action(
    app: Any,
    seat: str,
    action: dict[str, Any],
    expected_revision: str | None = None,
    *,
    detail: str = "summary",
) -> dict[str, Any]:
    """Execute one native action and return a slim receipt plus retrievable full detail."""
    if detail not in {"summary", "full"}:
        raise DomainError(
            "invalid_argument",
            "detail must be 'summary' (default) or 'full'.",
            {"detail": str(detail)},
        )
    full = _execute_action_core(app, seat, action, expected_revision)
    if full.get("action_type") == "undo":
        try:
            _invalidate_situation_baselines(app, seat, reason="undo")
        except Exception:
            # Baseline invalidation must never turn an already-applied native
            # undo into an MCP error. A missing baseline is equivalent to no cache.
            pass
    receipt_id = _store_full_receipt(app, seat, full)
    if detail == "full":
        result = copy.deepcopy(full)
        result["receipt_id"] = receipt_id
        result["detail"] = "full"
        result["detail_available"] = True
        return result
    return _build_slim_receipt(full, receipt_id)


def end_turn(app: Any, seat: str, expected_revision: str | None = None) -> dict[str, Any]:
    ctrl, view = _require_agent_turn(app, seat)
    revision = _revision(view)
    if expected_revision is not None and str(expected_revision) != revision:
        raise DomainError(
            "revision_conflict",
            "The game state changed since you read it. Refresh your view before ending the turn.",
            {"expected_revision": str(expected_revision), "current_revision": revision},
        )
    # Remember the final seat-visible picture before handing the turn to the
    # human. At the next agent turn the digest compares against this snapshot.
    try:
        _remember_turn_baseline(app, view)
        baseline_captured = True
    except Exception:
        # Reporting is an enhancement; never prevent a valid turn handoff.
        baseline_captured = False
    # This is the same coroutine the native End Turn button starts after its
    # optional reminders. The MCP call itself is the agent's explicit
    # confirmation. It still creates the native hotseat handoff dialog.
    app.sys.cr_run(ctrl._cr_end_turn, ctrl.game_proxy)
    return {
        "accepted": True,
        "turn": int(view.turn),
        "faction_ending": seat,
        "previous_revision": revision,
        "turn_report_baseline_captured": baseline_captured,
        "notice": "Turn ending is in progress. The native hotseat handoff will require the human to press Continue.",
    }


# Optional player-facing support views. Only query through the current seat.
def _in_support_box(uv, bbox):
    return not bbox or (bbox[0] <= uv[0] <= bbox[2] and bbox[1] <= uv[1] <= bbox[3])


def _support_box(raw):
    if raw is None:
        return None
    if (not isinstance(raw, list) or len(raw) != 4 or any(type(n) is not int for n in raw)
            or raw[0] > raw[2] or raw[1] > raw[3]):
        raise DomainError("invalid_argument", "bbox must be [min_u,min_v,max_u,max_v].")
    return raw


def _naval_assets(view, *, bbox=None, include_hexes=False):
    # GameProxy filters inactive assets. Both factions' visible BB billboards
    # display turns_left including the current turn. Never query future assets.
    rows = []
    for asset in view.get_visible_prepositioned_assets(faction=None) or ():
        if getattr(asset, "type", None) != "bb" or not getattr(asset, "is_active", True):
            continue
        turn = int(view.turn)
        left = getattr(asset, "turns_left", None)
        if callable(left):
            left = left()
        if left is None and getattr(asset, "timeout", None) is not None and getattr(asset, "turn", None) is not None:
            left = int(asset.turn) + int(asset.timeout) - turn
        if left is not None:
            left = int(left)
            if left <= 0:
                continue
        row = {"asset_id": int(asset.id), "faction": str(asset.faction),
               "uv": _as_uv(asset.uv), "turns_left": left,
               "last_active_turn": turn + left - 1 if left is not None else None,
               "withdrawal_turn": turn + left if left is not None else None}
        if include_hexes:
            row["coverage"] = [list(p) for p in _position_tuples(asset.target_uvs) if _in_support_box(p, bbox)]
        rows.append(row)
    return sorted(rows, key=lambda x: x["asset_id"])


def _cover(view, uv, faction):
    try:
        return [{k: row[k] for k in ("asset_id", "turns_left", "last_active_turn", "withdrawal_turn")}
                for row in _naval_assets(view, bbox=[*uv, *uv], include_hexes=True)
                if row["faction"] == str(faction) and row["coverage"]]
    except Exception:
        return None


def _naval_notice(view, result):
    try:
        ships = _naval_assets(view)
    except Exception:
        return
    if ships:
        result["naval_defense"] = ships
        result["naval_note"] = (
            "turns_left includes this turn. withdrawal_turn is the first unsupported turn. "
            "Use uoc2_get_support(section='naval') for covered hexes."
        )


def _hq_area(view, hq_id):
    # Same routing and faction index as Strips.hq_range_strip. No enemy routers.
    hq = next((h for h in _direct_hqs(view) if int(h.id) == int(hq_id)), None)
    if hq is None:
        raise DomainError("hq_not_found", "Choose an on-map HQ of your seat.")
    game = view._game
    router = game.hq_routes[game.get_faction_phase(hq.faction)]
    area = router.get_hq_area(int(hq_id))
    if area is None:
        raise ValueError("Native HQ area unavailable")
    return set(_position_tuples(area))


def _preview_support(view, unit, destination):
    try:
        in_range = tuple(destination) in _hq_area(view, unit.hq_id)
    except Exception:
        in_range = None
    return {"in_current_hq_range_at_destination": in_range,
            "naval_defense_at_destination": _cover(view, destination, getattr(unit, "faction", None))}


def _support_sheet(app, u):
    # Display properties of the UI unit sheet, never the temporary map position.
    out = {"name": _loc(app, getattr(u, "name_brief", None)),
           "type_name": _loc(app, getattr(u, "type_brief", None))}
    for attr in ("id", "type", "nationality", "act_st", "max_st", "sup_st", "weak",
                 "attack", "defense", "armor", "armor_def", "movement", "move", "xmove",
                 "exp", "xp", "equipment", "equipment_q", "max_spec", "loss_queue"):
        if hasattr(u, attr):
            out[attr] = _jsonable(getattr(u, attr))
    out["specialists"] = [
        {"name": _loc(app, getattr(spec, "name_brief", None)),
         **{k: _jsonable(getattr(spec, k)) for k in
            ("type", "idx", "active", "captured", "attack", "defense", "armor", "artillery", "flags") if hasattr(spec, k)}}
        for spec in (getattr(u, "specs", None) or ())]
    return out


def _arrival_sheets(app, view, uid):
    schedule = _enroute_inventory(app, view)
    rows = []
    for key in ("units", "enemy_units"):
        for item in schedule[key]:
            ident = item["id"]
            if uid is not None and ident != uid:
                continue
            row = {k: item.get(k) for k in ("id", "faction", "name", "delay", "deployable_now")}
            try:
                u = view.enroute_unit_view_object(ident)
                if u is None:
                    raise ValueError("No native sheet")
                row["sheet"] = _support_sheet(app, u)
            except Exception as exc:
                row["sheet_error"] = type(exc).__name__
            rows.append(row)
    if uid is not None and not rows:
        raise DomainError("unit_not_found", "No such unit in the visible arrival menu.")
    return rows


def _pool_rows(app, view, hid):
    hqs = [h for h in _direct_hqs(view) if hid is None or int(h.id) == hid]
    if hid is not None and not hqs:
        raise DomainError("hq_not_found", "Choose an on-map HQ of your seat.")
    result = []
    for hq in hqs:
        row = {"hq_id": int(hq.id), "items": []}
        try:
            for group in view.hq_deploy_all_turns(int(hq.id)) or ():
                for item in group.iter_data():
                    delay = getattr(item, "delay", getattr(group, "delay", None))
                    row["items"].append({
                        "delay": _jsonable(delay),
                        "turn": int(view.turn) + int(delay) if delay is not None else None,
                        "name": _loc(app, getattr(item, "name_brief", None)),
                        **{k: _jsonable(getattr(item, k)) for k in
                           ("item_type", "ident", "nationality", "equipment", "equipment_q",
                            "type_", "n", "price", "allow") if hasattr(item, k)}
                    })
        except Exception as exc:
            row["menu_error"] = type(exc).__name__
        result.append(row)
    return result


def _supply_coverage(view, kind, uv, side, bbox):
    own = side == "friendly"
    phase = int(view.viewer_id) if own else 1 - int(view.viewer_id)
    if kind == "hub":
        objects = view.get_visible_supply_hubs()
    else:
        objects = view.get_visible_supply_sources(phase) if own else view.get_enemy_visible_supply_sources()
    valid = {tuple(obj.uv) for obj in objects or ()
             if kind != "hub" or (str(obj.faction) == str(view.view_faction)) == own}
    if uv not in valid:
        raise DomainError("invalid_argument", "Choose a visible hub/source on the selected side.")
    proxy = view.get_supply_proxy(phase=phase, for_real=False)
    if kind == "hub":
        proxy.select_hub(uv)
        count = proxy.get_num_trucks(uv)
        if not count:
            raise ValueError("No trucks for selected hub")
        area = proxy.supply_hub_field(uv, count)
    else:
        proxy.select_source(uv)
        area = proxy.supply_source_area(uv)
    if area is None:
        raise DomainError("support_unavailable", "Selected source has no active supply area.")
    # Match the native selected overlay, including its exclusions and disruption.
    selected = proxy.get_supply_values(deploy_uvs=False).get("uvs_selected") or {}
    return {"uv": list(uv), "side": side,
            "coverage": [list(p) for p in _position_tuples(area) if _in_support_box(p, bbox)],
            "selected_cells": [[*p, _jsonable(selected[p])] for p in sorted(selected) if _in_support_box(p, bbox)]}


def _simulate_trucks(view, pairs, bbox):
    # Detached UI editor. Its private truck lists and computed routers are
    # disposable. Never invoke the Accept command, nor modify live hub objects.
    proxy = view.get_supply_proxy(phase=int(view.viewer_id), for_real=True)
    before = dict(proxy.get_current_supply_router()._calc_field())
    for uv, change in sorted(pairs, key=lambda x: x[1] > 0):
        for _ in range(abs(change)):
            old = proxy.get_num_trucks(uv)
            if change > 0:
                proxy.add_truck(uv)
            else:
                proxy.remove_truck(uv)
            if proxy.get_num_trucks(uv) != old + (1 if change > 0 else -1):
                raise ValueError("Editor did not accept all requested changes")
    after = dict(proxy.get_current_supply_router()._calc_field())
    gained, lost = set(after) - set(before), set(before) - set(after)
    delta = [[*p, _jsonable(before.get(p)), _jsonable(after.get(p))]
             for p in sorted(set(before) | set(after))
             if _in_support_box(p, bbox) and before.get(p) != after.get(p)]
    units = [(int(u.id), tuple(u.uv)) for u in _friendly_units(None, view)]
    return {"available": True, "trucks_now_and_next_three": _jsonable(proxy.available_trucks[:4]),
            "gained_unit_ids": sorted(uid for uid, p in units if p in gained),
            "lost_unit_ids": sorted(uid for uid, p in units if p in lost),
            "gained_hex_count": len(gained), "lost_hex_count": len(lost),
            "bbox": bbox, "cells": delta,
            "legend": "Rows [u,v,before,after]. Values [supply,disruption] or null outside network. "
                      "Only cells are cropped. Coverage at current positions, not a guaranteed resupply roll."}


def get_support(app, seat, params):
    _, view = _require_agent_turn(app, seat, allow_finished=True)
    section = params.get("section")
    bbox = _support_box(params.get("bbox"))
    result = {"section": section, "revision": _revision(view), "turn": int(view.turn), "read_only": True}
    try:
        if section == "naval":
            result["assets"] = _naval_assets(view, bbox=bbox, include_hexes=True)
            result["note"] = "Visible active ships only. turns_left includes now. withdrawal_turn is exclusive."
        elif section == "hq_range":
            if params.get("hq_id") is None:
                raise DomainError("invalid_argument", "hq_range requires hq_id.")
            result["hq_id"] = int(params["hq_id"])
            area = _hq_area(view, result["hq_id"])
            result["coverage"] = [list(p) for p in sorted(area) if _in_support_box(p, bbox)]
        elif section in {"hub", "source"}:
            side = params.get("side", "friendly")
            if side not in {"friendly", "enemy"}:
                raise DomainError("invalid_argument", "side must be friendly or enemy")
            result.update(_supply_coverage(view, section, _edge_uv(params.get("uv")), side, bbox))
        elif section == "pool":
            result["headquarters"] = _pool_rows(app, view, params.get("hq_id"))
            result["note"] = "Native deploy menu. An empty list may reflect unavailable CP. Use HQ options for legality."
        elif section == "arrivals":
            result["units"] = _arrival_sheets(app, view, params.get("unit_id"))
        elif section == "briefing":
            info = view.briefing_info()
            result["briefing"] = {
                "scenario": _loc(app, getattr(info, "scenario_name_brief", None)),
                "date": _loc(app, getattr(info, "date_brief", None)),
                "situation": _loc(app, getattr(info, "situation_brief", None)),
                "turn_limit": int(info.scenario_len),
            }
        else:
            raise DomainError("invalid_argument", "Unknown support section.")
    except DomainError:
        raise
    except Exception as exc:
        raise DomainError("support_unavailable", f"Native {section} view unavailable ({type(exc).__name__}).") from exc
    return result


def _battle_support(view, asset_id, shifts=None):
    row = {"asset_id": _jsonable(asset_id)}
    if isinstance(shifts, dict) and "naval_guns" in shifts:
        row["shift"] = _jsonable(shifts["naval_guns"])
    try:
        for ship in _naval_assets(view):
            if ship["asset_id"] == asset_id:
                row.update(ship)
                break
    except Exception:
        pass
    return row


def _landing_preview(app, view, public):
    kind = public["kind"]
    uv = _edge_uv(public["to"])
    defender = next((u for u in _visible_enemies(view) if tuple(u.uv) == uv), None)
    if defender is None or int(defender.id) != int(public.get("target_id", defender.id)):
        return {"combat_preview_available": False, "preview_reason": "No visible defender at destination."}
    try:
        attacker = (public["unit_id"] if kind == "para_drop" else
                    view.get_unit_id_at_card_position(int(public["card_position"])))
        odds = getattr(view, kind + "_odds")(attacker, int(defender.id))
        if odds is None or not getattr(odds, "possible", True):
            return {"combat_preview_available": False, "preview_reason": "No native combat forecast."}
        summary = _combat_summary(app, odds, view)
        return {"combat_preview_available": True, "target_id": int(defender.id),
                "odds": summary, "explanation": _combat_forecast(summary)}
    except Exception as exc:
        return {"combat_preview_available": False, "preview_reason": type(exc).__name__}
