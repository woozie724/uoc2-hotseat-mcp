"""In-process Unity of Command 2 bridge.

This file is loaded by native/bridge.cpp inside the game process. Every call
that touches game objects is queued and drained on the game's main thread by
the DLL's Py_AddPendingCall callback. Writes wait for the UI frame boundary.
The socket thread never mutates the game.
"""

from __future__ import annotations

import ctypes
import hashlib
import importlib.util
import json
import os
import queue
import socket
import sys
import threading
import time
import traceback
import types
import uuid
import weakref
from collections import OrderedDict
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
STATE = ROOT / ".state"
NATIVE_DLL = ROOT / "native" / "bridge.dll"
SESSION_FILE = STATE / "bridge.json"
LOG_FILE = ROOT / "logs" / "bridge.log"
BRIDGE_VERSION = "0.7.2"

_ROOT_LOCK = threading.RLock()
_INSTALLED = False
_WORK_QUEUE: "queue.Queue[dict[str, Any]]" = queue.Queue()
_FRAME_WRITES: "queue.SimpleQueue[dict[str, Any]]" = queue.SimpleQueue()
_SPECTATOR: Any = None
_SERVER: socket.socket | None = None
_TOKEN = ""
_DOMAIN_MODULE: Any = None
_DOMAIN_MTIME = 0.0
_EXECUTIONS: "OrderedDict[str, dict[str, Any]]" = OrderedDict()
_END_TURNS: "OrderedDict[str, dict[str, Any]]" = OrderedDict()
_PLAN_RESOLUTIONS: "OrderedDict[str, dict[str, Any]]" = OrderedDict()
_WRITE_LOCK = threading.Lock()
_EVENT_LOG: list[dict[str, Any]] = []
_EVENT_SEQ = 0
_EVENT_GAME_ID: int | None = None
_GAME_SCOPE_IDS: "OrderedDict[int, tuple[Any, str]]" = OrderedDict()


def _log(message: str) -> None:
    try:
        LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y-%m-%d %H:%M:%S")
        with LOG_FILE.open("a", encoding="utf-8") as stream:
            stream.write(f"{stamp} {message}\n")
    except OSError:
        pass


def _game_app() -> types.SimpleNamespace:
    import uoc2.globals as game_globals

    app = game_globals.app
    if app is None:
        raise RuntimeError("game globals.app is not initialized")
    return app


def _write_session_file(port: int) -> None:
    STATE.mkdir(parents=True, exist_ok=True)
    payload = {
        "pid": os.getpid(),
        "port": port,
        "token": _TOKEN,
        "protocol": 1,
        "bridge_version": BRIDGE_VERSION,
        "started_at": time.time(),
        "bridge": str(Path(__file__).resolve()),
    }
    temporary = SESSION_FILE.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(payload), encoding="utf-8")
    os.replace(temporary, SESSION_FILE)


def _domain() -> Any:
    global _DOMAIN_MODULE, _DOMAIN_MTIME
    path = ROOT / "bridge" / "domain.py"
    mtime = path.stat().st_mtime_ns
    if _DOMAIN_MODULE is None or mtime != _DOMAIN_MTIME:
        spec = importlib.util.spec_from_file_location("_uoc2_mcp_domain", path)
        if spec is None or spec.loader is None:
            raise RuntimeError(f"cannot load bridge domain module from {path}")
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module
        spec.loader.exec_module(module)
        _DOMAIN_MODULE = module
        _DOMAIN_MTIME = mtime
        _log("bridge domain module loaded")
    return _DOMAIN_MODULE


def _bind_spectator(seat: str) -> None:
    """Install once on the live UI instance, even if still at the main menu."""
    global _SPECTATOR
    app = _game_app()
    if getattr(app, "sys", None) is None:
        return
    if _SPECTATOR is None or _SPECTATOR.ui is not app.sys:
        path = ROOT / "bridge" / "spectator.py"
        spec = importlib.util.spec_from_file_location("_uoc2_mcp_spectator", path)
        if spec is None or spec.loader is None:
            raise RuntimeError("Cannot load the local spectator controls")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        spectator = module.Spectator(app, _log, _run_frame_writes)
        spectator.install()
        _SPECTATOR = spectator
    _SPECTATOR.seat = seat


def _remember(cache: "OrderedDict[str, dict[str, Any]]", key: str | None, value: dict[str, Any]) -> None:
    if not key:
        return
    cache[key] = value
    cache.move_to_end(key)
    while len(cache) > 256:
        cache.popitem(last=False)


def _idempotency_signature(request: dict[str, Any]) -> str:
    canonical = json.dumps(
        request, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _bridge_game_token(game: Any) -> str | None:
    if game is None:
        return None
    entry = _GAME_SCOPE_IDS.get(id(game))
    if entry is not None and entry[0]() is game:
        _GAME_SCOPE_IDS.move_to_end(id(game))
        return entry[1]
    token = "game_" + uuid.uuid4().hex
    try:
        reference: Any = weakref.ref(game)
    except TypeError:
        def reference(game: Any = game) -> Any:
            return game
    _GAME_SCOPE_IDS[id(game)] = (reference, token)
    _GAME_SCOPE_IDS.move_to_end(id(game))
    while len(_GAME_SCOPE_IDS) > 32:
        _GAME_SCOPE_IDS.popitem(last=False)
    return token


def _idempotency_scope(app: Any, seat: str, kind: str, key: str) -> str:
    """Cache identity includes game object, seat, operation and caller key."""
    ctrl = getattr(getattr(app, "ctrl", None), "world_ctrl", None)
    game = getattr(getattr(ctrl, "game_proxy", None), "_game", None)
    return f"{_bridge_game_token(game) or 'no-game'}:{seat}:{kind}:{key}"


def _cached_replay(
    cache: "OrderedDict[str, dict[str, Any]]",
    scope_key: str | None,
    signature: str,
    domain: Any,
    key: str | None,
) -> dict[str, Any] | None:
    if not scope_key:
        return None
    entry = cache.get(scope_key)
    if entry is None:
        return None
    if entry.get("signature") != signature:
        raise domain.DomainError(
            "idempotency_key_conflict",
            "This idempotency_key was already used for different request parameters in the same game and seat. "
            "Use a new key for a new operation; do not reuse it to retry a different action.",
            {"idempotency_key": key, "reason": "same key, different game/seat/operation/parameters"},
        )
    return {**entry["payload"], "replayed": True}


def _remember_idempotent(
    cache: "OrderedDict[str, dict[str, Any]]",
    scope_key: str | None,
    signature: str,
    payload: dict[str, Any],
) -> None:
    if scope_key:
        _remember(cache, scope_key, {"signature": signature, "payload": payload})


def _event_scope(app: Any) -> None:
    """Start a fresh in-memory event log whenever another game object loads."""
    global _EVENT_LOG, _EVENT_SEQ, _EVENT_GAME_ID
    ctrl = getattr(getattr(app, "ctrl", None), "world_ctrl", None)
    game = getattr(getattr(ctrl, "game_proxy", None), "_game", None)
    game_id = id(game) if game is not None else None
    if game_id is not None and game_id != _EVENT_GAME_ID:
        _EVENT_GAME_ID = game_id
        _EVENT_LOG = []
        _EVENT_SEQ = 0


def _append_event(app: Any, event: dict[str, Any], status: dict[str, Any] | None = None) -> dict[str, Any]:
    global _EVENT_SEQ
    _event_scope(app)
    _EVENT_SEQ += 1
    stored = dict(event)
    stored["event_id"] = _EVENT_SEQ
    if status:
        stored["turn"] = status.get("turn")
        stored["revision"] = status.get("revision") or status.get("state_revision")
    if stored.get("revision") is None and status and status.get("state_revision"):
        stored["revision"] = status["state_revision"]
    _EVENT_LOG.append(stored)
    if len(_EVENT_LOG) > 500:
        del _EVENT_LOG[:-500]
    return stored


def _append_semantic_events(app: Any, result: dict[str, Any], status: dict[str, Any]) -> list[dict[str, Any]]:
    saved = []
    for event in _domain().semantic_events(result):
        event["revision"] = result.get("state_revision")
        saved.append(_append_event(app, event, status))
    return saved


def _events_since(since_event_id: int, limit: int) -> list[dict[str, Any]]:
    limit = max(1, min(int(limit), 100))
    return [event for event in _EVENT_LOG if int(event["event_id"]) > int(since_event_id)][:limit]


def _events_page(since_event_id: int, limit: int) -> dict[str, Any]:
    """Return one exclusive-after-ID page plus unambiguous resume metadata.

    ``cursor`` is the ledger high-water mark, not the end of this page.  A
    paginated caller must feed ``next_since_event_id`` back as the next
    ``since_event_id``; incrementing the last returned ID by hand can skip an
    event (for example, limit=100 ending at 100 followed by since=101 skips
    event 101 because the predicate is strictly greater-than).
    """
    since = max(0, int(since_event_id))
    limit = max(1, min(int(limit), 100))
    matching = [event for event in _EVENT_LOG if int(event["event_id"]) > since]
    page = matching[:limit]
    next_since = int(page[-1]["event_id"]) if page else since
    return {
        "events": page,
        "returned_count": len(page),
        "limit": limit,
        "has_more": len(matching) > limit,
        "next_since_event_id": next_since,
        "since_event_id": since,
        "since_semantics": "exclusive: only event_id > since_event_id are returned",
        # Kept for clients predating paging metadata: this is always the
        # newest ledger sequence, NOT necessarily the end of this page.
        "cursor": _EVENT_SEQ,
        "oldest_available_event_id": _EVENT_LOG[0]["event_id"] if _EVENT_LOG else None,
        "newest_available_event_id": _EVENT_LOG[-1]["event_id"] if _EVENT_LOG else None,
        "hint": (
            "To continue paging, pass next_since_event_id as since_event_id. "
            "cursor is only the global high-water mark and may skip unread events."
        ),
    }


def _dispatch(method: str, params: dict[str, Any]) -> dict[str, Any]:
    """Runs on the game's main thread."""
    if method == "ping":
        app = _game_app()
        return {
            "pid": os.getpid(),
            "python": sys.version,
            "thread": threading.current_thread().name,
            "bridge_version": BRIDGE_VERSION,
            "script": __file__,
        }
    if method == "_poll_after_end":
        domain = _domain()
        app = _game_app()
        seat = str(params["seat"])
        status = domain.get_status(app, seat)
        if not status.get("in_game"):
            return {"settled": True, "status": status}
        if status.get("finished"):
            return {"settled": True, "status": status}
        # Some transient notifications can open a modal while our side is
        # still the phasing faction. Wait until the canonical phasing faction
        # actually leaves our seat (or the game finishes).
        if status.get("active_faction") != seat:
            return {"settled": True, "status": status}
        return {"settled": False, "status": status}
    app = _game_app()
    domain = _domain()
    seat = str(params.get("seat", ""))
    if method == "status":
        status = domain.get_status(app, seat)
        if _SPECTATOR is not None and _SPECTATOR.seat == seat:
            status["spectator"] = _SPECTATOR.status()
        _event_scope(app)
        if status.get("in_game"):
            status["event_cursor"] = _EVENT_SEQ
        return status
    if method == "turn_digest":
        digest = domain.turn_digest(app, seat)
        if _SPECTATOR is not None and _SPECTATOR.seat == seat and _SPECTATOR.status().get("game_tips_open"):
            digest["game_tips_open"] = True
            digest["game_tips_hint"] = "Use uoc2_close_game_tips to dismiss the startup guide."
        _event_scope(app)
        digest["event_cursor"] = _EVENT_SEQ
        digest["recent_events"] = [
            {"event_id": event.get("event_id"), "type": event.get("type"), "summary": event.get("summary")}
            for event in _event_log_tail(3)
        ]
        since = params.get("since_event_id")
        if since is not None:
            page = _events_page(int(since), 20)
            digest["new_events"] = page["events"]
            digest["new_events_paging"] = {
                key: page[key]
                for key in (
                    "returned_count",
                    "limit",
                    "has_more",
                    "next_since_event_id",
                    "since_event_id",
                    "since_semantics",
                    "oldest_available_event_id",
                    "newest_available_event_id",
                    "hint",
                )
            }
        return digest
    if method == "get_unit_guidance":
        guidance = domain.unit_guidance(
            app,
            seat,
            int(params["unit_id"]),
            goal_uv=params.get("goal_uv"),
            goal_objective_id=params.get("goal_objective_id"),
            limit=int(params.get("limit", 5)),
        )
        _event_scope(app)
        guidance["event_cursor"] = _EVENT_SEQ
        return guidance
    if method == "get_events":
        _event_scope(app)
        since_id = int(params.get("since_event_id", 0))
        return _events_page(since_id, int(params.get("limit", 20)))
    if method == "turn_brief":
        return domain.turn_brief(app, seat)
    if method == "list_units":
        return domain.list_units(app, seat, str(params.get("filter", "all")))
    if method == "get_unit":
        return domain.get_unit(app, seat, int(params["unit_id"]))
    if method == "get_unit_options":
        return domain.get_unit_options(
            app,
            seat,
            int(params["unit_id"]),
            verbose=bool(params.get("verbose", False)),
        )
    if method == "list_hqs":
        return domain.list_hqs(app, seat)
    if method == "get_hq_options":
        return domain.get_hq_options(
            app,
            seat,
            int(params["hq_id"]),
            kind=params.get("kind"),
            offset=params.get("offset", 0),
            limit=params.get("limit"),
        )
    if method == "get_strategic_options":
        options = domain.get_strategic_options(
            app,
            seat,
            kind=params.get("kind"),
            group=params.get("group"),
            offset=params.get("offset", 0),
            limit=params.get("limit"),
        )
        _event_scope(app)
        options["event_cursor"] = _EVENT_SEQ
        return options
    if method == "get_map":
        return domain.get_map(app, seat, params.get("bbox"), rich=bool(params.get("rich", False)))
    if method == "get_situation":
        return domain.get_situation(
            app,
            seat,
            params.get("bbox"),
            overlays=params.get("overlays"),
            delta=bool(params.get("delta", False)),
            since_view_token=params.get("since_view_token"),
        )
    if method == "get_support":
        return domain.get_support(app, seat, params)
    if method == "get_extra_info":
        return domain.get_extra_info(app, seat, params.get("include"))
    if method == "preview_action":
        return domain.preview_action(app, seat, params["action"])
    if method == "resolve_plan_actions":
        # Resolve the whole plan once at its starting revision.  The server
        # sends the resulting plain native actions on later steps, so a handle
        # issued at plan start is not expected to match the new revision after
        # step 1.  Keeping this memoized by plan_key also lets an idempotent
        # retry reach the existing per-step replay cache instead of expiring.
        key = params.get("plan_key")
        request = {
            "steps": params.get("steps"),
            "expected_revision": params.get("expected_revision"),
        }
        signature = _idempotency_signature(request)
        scope_key = (
            _idempotency_scope(app, seat, "resolve_plan_actions", str(key))
            if key
            else None
        )
        replayed = _cached_replay(
            _PLAN_RESOLUTIONS, scope_key, signature, domain, key
        )
        if replayed is not None:
            return replayed
        result = domain.resolve_plan_actions(
            app,
            seat,
            params.get("steps"),
            params.get("expected_revision"),
        )
        _remember_idempotent(_PLAN_RESOLUTIONS, scope_key, signature, result)
        return result
    if method == "execute_action":
        key = params.get("idempotency_key")
        request = {
            "action": params.get("action"),
            "expected_revision": params.get("expected_revision"),
            "detail": params.get("detail", "summary"),
        }
        signature = _idempotency_signature(request)
        scope_key = (
            _idempotency_scope(app, seat, "execute_action", str(key)) if key else None
        )
        replayed = _cached_replay(_EXECUTIONS, scope_key, signature, domain, key)
        if replayed is not None:
            return replayed
        result = domain.execute_action(
            app,
            seat,
            params["action"],
            params.get("expected_revision"),
            detail=params.get("detail", "summary"),
        )
        payload = {
            "result": result,
            "status": domain.get_status(app, seat),
            "revision": result.get("state_revision"),
        }
        event_source = result
        if params.get("detail", "summary") == "summary":
            # Semantic memory needs the native record; the caller still gets
            # only the slim receipt and can fetch full detail by receipt_id.
            event_source = domain.get_action_detail(app, seat, result["receipt_id"])["receipt"]
        payload["events"] = _append_semantic_events(app, event_source, payload["status"])
        payload["event_cursor"] = _EVENT_SEQ
        _remember_idempotent(_EXECUTIONS, scope_key, signature, payload)
        return payload
    if method == "end_turn":
        key = params.get("idempotency_key")
        request = {"expected_revision": params.get("expected_revision")}
        signature = _idempotency_signature(request)
        scope_key = (
            _idempotency_scope(app, seat, "end_turn", str(key)) if key else None
        )
        replayed = _cached_replay(_END_TURNS, scope_key, signature, domain, key)
        if replayed is not None:
            return replayed
        result = domain.end_turn(app, seat, params.get("expected_revision"))
        status = domain.get_status(app, seat)
        _append_event(
            app,
            {
                "type": "turn_end",
                "seat": seat,
                "summary": f"{seat} ended the turn; native hotseat handoff requested.",
                "revision": result.get("previous_revision"),
            },
            status,
        )
        result["event_cursor"] = _EVENT_SEQ
        _remember_idempotent(_END_TURNS, scope_key, signature, result)
        return result
    if method == "get_action_detail":
        return domain.get_action_detail(app, seat, params.get("receipt_id"))
    raise ValueError(f"unknown bridge method: {method}")


def _event_log_tail(count: int) -> list[dict[str, Any]]:
    return list(_EVENT_LOG[-max(0, int(count)):]) if _EVENT_LOG else []


def _run_frame_writes() -> None:
    # A pending call can interrupt an input handler or an animation update.
    # Submit mutations only between event processing and the next UI tick.
    if not _FRAME_WRITES.empty():
        _process_job(_FRAME_WRITES.get_nowait(), at_frame=True)


def _drain_pending_calls() -> None:
    """Main-thread callback scheduled by native bridge.dll."""
    while True:
        try:
            job = _WORK_QUEUE.get_nowait()
        except queue.Empty:
            return
        _process_job(job)


def _process_job(job: dict[str, Any], *, at_frame: bool = False) -> None:
    method, params = job["method"], job["params"]
    try:
        seat = params.get("seat")
        if time.monotonic() >= job["deadline"]:
            raise TimeoutError("Expired request discarded before dispatch")
        if at_frame:
            if _SPECTATOR.seat != seat:
                raise RuntimeError("Active spectator seat changed before dispatch")
            result = _SPECTATOR.write(_dispatch, method, params)
        else:
            if seat in ("allies", "axis"):
                _bind_spectator(seat)
            if method in {"execute_action", "end_turn", "close_game_tips"}:
                if seat not in ("allies", "axis") or _SPECTATOR is None:
                    raise ValueError("A valid seat and initialized UI are required for game actions")
                _FRAME_WRITES.put(job)
                return
            result = _dispatch(method, params)
        job["result"] = {"ok": True, "value": result}
    except BaseException as exc:  # Return domain failures to MCP, never kill game loop.
        error = {"type": type(exc).__name__, "message": str(exc)}
        if hasattr(exc, "code"):
            error["code"] = str(exc.code)
            _log(f"domain rejected method={method} code={error['code']}: {exc}")
        else:
            _log(f"dispatch failed method={method}: {exc!r}\n{traceback.format_exc()}")
        if hasattr(exc, "details"):
            error["details"] = exc.details
        job["result"] = {"ok": False, "error": error, "traceback": traceback.format_exc()}
    job["event"].set()


def _submit(method: str, params: dict[str, Any], timeout: float) -> dict[str, Any]:
    schedule = ctypes.CDLL(str(NATIVE_DLL)).McpSchedule
    schedule.argtypes = []
    schedule.restype = ctypes.c_int
    job: dict[str, Any] = {
        "method": method,
        "params": params,
        "deadline": time.monotonic() + timeout,
        "event": threading.Event(),
    }
    _WORK_QUEUE.put(job)
    rc = schedule()
    if rc != 0:
        # Should not normally happen, but do not wait for a callback that was
        # never accepted. The caller gets a useful transport error.
        try:
            _WORK_QUEUE.queue.remove(job)
        except ValueError:
            pass
        raise RuntimeError(f"Py_AddPendingCall failed with {rc}")
    if not job["event"].wait(timeout):
        raise TimeoutError(
            "the game main thread did not process the request in time; "
            "bring the game window to the foreground or dismiss a blocking dialog"
        )
    return job["result"]


def _read_request(conn: socket.socket) -> dict[str, Any] | None:
    chunks: list[bytes] = []
    total = 0
    while True:
        piece = conn.recv(65536)
        if not piece:
            if not chunks:
                return None
            break
        chunks.append(piece)
        total += len(piece)
        if b"\n" in piece or total > 4 * 1024 * 1024:
            break
    data = b"".join(chunks)
    line = data.split(b"\n", 1)[0]
    if not line:
        return None
    return json.loads(line.decode("utf-8"))


def _handle_connection(conn: socket.socket) -> None:
    with conn:
        conn.settimeout(120)
        try:
            request = _read_request(conn)
            if request is None:
                return
            if request.get("token") != _TOKEN:
                response = {
                    "id": request.get("id"),
                    "ok": False,
                    "error": {"type": "AuthenticationError", "message": "bad bridge token"},
                }
            else:
                method = str(request.get("method", ""))
                params = request.get("params") or {}
                timeout = float(request.get("timeout", 30))
                try:
                    if method in {"execute_action", "end_turn", "close_game_tips"}:
                        with _WRITE_LOCK:
                            result = _submit(method, params, timeout)
                    else:
                        result = _submit(method, params, timeout)
                    if method == "end_turn" and result.get("ok"):
                        deadline = time.monotonic() + min(max(timeout, 5.0), 40.0)
                        while time.monotonic() < deadline:
                            time.sleep(0.10)
                            try:
                                poll = _submit("_poll_after_end", {"seat": params.get("seat", "")}, 4)
                            except TimeoutError:
                                continue
                            if poll.get("ok") and poll.get("value", {}).get("settled"):
                                value = result["value"]
                                value["status"] = poll["value"]["status"]
                                value["handoff_visible"] = bool(
                                    value["status"].get("phase") == "handoff"
                                    and value["status"].get("modal_open")
                                )
                                break
                        else:
                            result["value"]["handoff_pending"] = True
                    response = {"id": request.get("id"), **result}
                except BaseException as exc:
                    response = {
                        "id": request.get("id"),
                        "ok": False,
                        "error": {"type": type(exc).__name__, "message": str(exc)},
                    }
            conn.sendall((json.dumps(response, ensure_ascii=False) + "\n").encode("utf-8"))
        except BaseException as exc:
            _log(f"connection error: {exc!r}\n{traceback.format_exc()}")
            try:
                response = {
                    "ok": False,
                    "error": {"type": type(exc).__name__, "message": str(exc)},
                }
                conn.sendall((json.dumps(response) + "\n").encode("utf-8"))
            except OSError:
                pass


def _serve() -> None:
    global _SERVER
    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    server.bind(("127.0.0.1", 0))
    server.listen(8)
    _SERVER = server
    port = server.getsockname()[1]
    _write_session_file(port)
    _log(f"listening on 127.0.0.1:{port}, pid={os.getpid()}")
    while True:
        conn, _ = server.accept()
        threading.Thread(
            target=_handle_connection,
            args=(conn,),
            name="uoc2-mcp-connection",
            daemon=True,
        ).start()


def install() -> None:
    global _INSTALLED, _TOKEN
    with _ROOT_LOCK:
        if _INSTALLED:
            return
        # Fail early (and visibly in native.log) if this is not the right process.
        app = _game_app()
        if not hasattr(app, "ctrl"):
            raise RuntimeError("UOC2 app has no ctrl; cannot install bridge")
        STATE.mkdir(parents=True, exist_ok=True)
        _TOKEN = uuid.uuid4().hex
        _INSTALLED = True
        threading.Thread(
            target=_serve, name="uoc2-mcp-server", daemon=True
        ).start()
        _log("bridge installed")
