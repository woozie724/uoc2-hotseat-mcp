"""MCP-side connection manager for the in-game bridge."""

from __future__ import annotations

import ctypes
import json
import os
import socket
import subprocess
import time
import uuid
from ctypes import wintypes
from pathlib import Path
from typing import Any

from .winject import InjectionError, inject_bridge


ROOT = Path(__file__).resolve().parents[1]
GAME_EXE = ROOT.parent / "uoc2.exe"
STATE = ROOT / ".state"
SESSION_FILE = STATE / "bridge.json"
LOG_DIR = ROOT / "logs"
# The spectator input and frame hooks require a new in-process bridge.
EXPECTED_BRIDGE_VERSION = "0.7.0"


class BridgeError(RuntimeError):
    def __init__(self, code: str, message: str, details: dict[str, Any] | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details or {}


class MCPUserError(RuntimeError):
    def __init__(self, code: str, message: str, details: dict[str, Any] | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details or {}


def _find_game_window_pids() -> list[int]:
    if os.name != "nt":
        return []
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    enum_proc_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.IsWindowVisible.restype = wintypes.BOOL
    user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetWindowTextW.restype = ctypes.c_int
    user32.GetWindowThreadProcessId.argtypes = [
        wintypes.HWND,
        ctypes.POINTER(wintypes.DWORD),
    ]
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    user32.EnumWindows.argtypes = [enum_proc_type, wintypes.LPARAM]
    user32.EnumWindows.restype = wintypes.BOOL
    pids: set[int] = set()

    def callback(hwnd, _lparam):
        if not user32.IsWindowVisible(hwnd):
            return True
        title = ctypes.create_unicode_buffer(256)
        user32.GetWindowTextW(hwnd, title, 256)
        if title.value.strip() == "Unity of Command 2":
            pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if pid.value:
                pids.add(int(pid.value))
        return True

    user32.EnumWindows(enum_proc_type(callback), 0)
    return sorted(pids)


def _pid_is_game(pid: int) -> bool:
    if pid in _find_game_window_pids():
        return True
    # During startup the window title may not exist yet. Query the image name
    # through tasklist so an auto-launched process can still be recognized.
    try:
        completed = subprocess.run(
            ["tasklist", "/FI", f"PID eq {int(pid)}", "/FO", "CSV", "/NH"],
            capture_output=True,
            text=True,
            timeout=4,
            check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return "uoc2.exe" in completed.stdout.lower()
    except Exception:
        return False


class GameClient:
    def __init__(self, *, log=None) -> None:
        self.log = log or (lambda _message: None)
        self._session: dict[str, Any] | None = None
        self._last_connect_attempt = 0.0

    def _write_log(self, message: str) -> None:
        try:
            LOG_DIR.mkdir(parents=True, exist_ok=True)
            stamp = time.strftime("%Y-%m-%d %H:%M:%S")
            with (LOG_DIR / "mcp.log").open("a", encoding="utf-8") as stream:
                stream.write(f"{stamp} {message}\n")
        except OSError:
            pass
        try:
            self.log(message)
        except Exception:
            pass

    def _read_session(self) -> dict[str, Any] | None:
        try:
            payload = json.loads(SESSION_FILE.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if not isinstance(payload, dict):
            return None
        if not all(key in payload for key in ("pid", "port", "token")):
            return None
        return payload

    def _raw_rpc(
        self,
        session: dict[str, Any],
        method: str,
        params: dict[str, Any] | None = None,
        *,
        timeout: float = 30.0,
    ) -> dict[str, Any]:
        request = {
            "token": session["token"],
            "id": uuid.uuid4().hex,
            "method": method,
            "params": params or {},
            "timeout": max(1.0, float(timeout) - 2.0),
        }
        conn = socket.create_connection(("127.0.0.1", int(session["port"])), timeout=4.0)
        with conn:
            conn.settimeout(float(timeout) + 5.0)
            conn.sendall((json.dumps(request, ensure_ascii=False) + "\n").encode("utf-8"))
            buffer = bytearray()
            while b"\n" not in buffer:
                piece = conn.recv(65536)
                if not piece:
                    break
                buffer.extend(piece)
                if len(buffer) > 16 * 1024 * 1024:
                    raise BridgeError("transport_error", "Bridge response exceeded 16 MiB.")
        if not buffer:
            raise BridgeError("transport_error", "The game bridge closed the connection without a response.")
        try:
            return json.loads(buffer.split(b"\n", 1)[0].decode("utf-8"))
        except ValueError as exc:
            raise BridgeError("transport_error", f"Bridge returned invalid JSON: {exc}") from exc

    def _ping(self, session: dict[str, Any], timeout: float = 5.0) -> dict[str, Any] | None:
        try:
            response = self._raw_rpc(session, "ping", timeout=timeout)
        except (OSError, BridgeError, TimeoutError):
            return None
        if response.get("ok") and isinstance(response.get("value"), dict):
            return response
        return None

    def _remember_session(self, session: dict[str, Any]) -> None:
        self._session = session
        self._write_log(
            f"connected to game pid={session.get('pid')} port={session.get('port')} "
            f"bridge_version={session.get('bridge_version')}"
        )

    def _adopt_existing(self, require_pid: int | None = None) -> bool:
        session = self._read_session()
        if not session:
            return False
        if require_pid is not None and int(session.get("pid", 0)) != int(require_pid):
            return False
        pong = self._ping(session)
        if not pong:
            return False
        version = str(pong["value"].get("bridge_version", session.get("bridge_version", "")))
        if version != EXPECTED_BRIDGE_VERSION:
            raise MCPUserError(
                "bridge_version_mismatch",
                "The running game has an older or incompatible MCP bridge loaded. "
                "Close the game window completely and let this MCP server launch a new one.",
                {"running": version, "expected": EXPECTED_BRIDGE_VERSION},
            )
        self._remember_session(session)
        return True

    def ensure_connected(self, *, auto_launch: bool = False) -> dict[str, Any]:
        if self._session and self._ping(self._session, timeout=3.0):
            return self._session
        self._session = None
        if self._adopt_existing():
            assert self._session is not None
            return self._session

        # Avoid multiple heavy attach attempts from concurrent tool calls.
        now = time.monotonic()
        if now - self._last_connect_attempt < 1.0:
            raise MCPUserError("game_not_connected", "No connected game; retry shortly.")
        self._last_connect_attempt = now

        pids = _find_game_window_pids()
        if pids:
            pid = pids[0]
            if len(pids) > 1:
                self._write_log(f"multiple game windows found {pids}; attaching to {pid}")
            return self._attach(pid)
        if auto_launch:
            return self.launch()
        raise MCPUserError(
            "game_not_running",
            "Unity of Command 2 is not running. Start a hotseat game, or call uoc2_launch_game to let MCP launch and attach to it.",
        )

    def launch(self) -> dict[str, Any]:
        if _find_game_window_pids():
            return self.ensure_connected(auto_launch=False)
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        STATE.mkdir(parents=True, exist_ok=True)
        existing_session = self._read_session()
        if existing_session and not _pid_is_game(int(existing_session.get("pid", 0))):
            SESSION_FILE.unlink(missing_ok=True)
        stdout_path = LOG_DIR / "game-stdout.log"
        stderr_path = LOG_DIR / "game-stderr.log"
        started = time.monotonic()
        stdout = stdout_path.open("ab")
        stderr = stderr_path.open("ab")
        try:
            proc = subprocess.Popen(
                [str(GAME_EXE)],
                cwd=str(GAME_EXE.parent),
                stdin=subprocess.DEVNULL,
                stdout=stdout,
                stderr=stderr,
                creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP,
                close_fds=True,
            )
        finally:
            stdout.close()
            stderr.close()
        (STATE / "game_pid.txt").write_text(str(proc.pid), encoding="ascii")
        self._write_log(f"launched game pid={proc.pid}")

        # The game announces its main menu in logs roughly 11 seconds after
        # process start. Give the owned Python UI time to construct app.ctrl
        # before loading the bridge; otherwise install() has nothing to bind.
        deadline = time.monotonic() + 45
        while time.monotonic() < deadline and proc.pid not in _find_game_window_pids():
            if proc.poll() is not None:
                raise MCPUserError("game_exited", f"The game exited during launch (code {proc.returncode}).")
            time.sleep(0.25)
        if proc.poll() is not None:
            raise MCPUserError("game_exited", f"The game exited during launch (code {proc.returncode}).")
        remaining = 11.0 - (time.monotonic() - started)
        if remaining > 0:
            time.sleep(remaining)
        return self._attach(proc.pid)

    def _attach(self, pid: int) -> dict[str, Any]:
        STATE.mkdir(parents=True, exist_ok=True)
        session = self._read_session()
        if session and int(session.get("pid", 0)) == int(pid):
            # A concurrent injector may have just loaded the bridge.
            if self._adopt_existing(require_pid=pid):
                assert self._session is not None
                return self._session
            SESSION_FILE.unlink(missing_ok=True)
        self._write_log(f"injecting bridge DLL into pid={pid}")
        try:
            inject_bridge(pid)
        except InjectionError as exc:
            self._write_log(f"injection failed: {exc}")
            raise MCPUserError(
                "bridge_injection_failed",
                "Could not load the MCP bridge into the running game. Close the game and call uoc2_launch_game. "
                "See MCP/logs/bridge.log, MCP/native/native.log and MCP/logs/mcp.log for diagnostics.",
                {"detail": str(exc)},
            ) from exc
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            if self._adopt_existing(require_pid=pid):
                assert self._session is not None
                return self._session
            time.sleep(0.2)
        self._write_log("bridge session did not appear after injection")
        raise MCPUserError(
            "bridge_not_ready",
            "The bridge DLL loaded but did not report a session. Check MCP/logs/bridge.log and MCP/native/native.log.",
        )

    def rpc(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        *,
        timeout: float = 30.0,
        auto_launch: bool = False,
    ) -> Any:
        session = self.ensure_connected(auto_launch=auto_launch)
        try:
            response = self._raw_rpc(session, method, params, timeout=timeout)
        except (OSError, TimeoutError, BridgeError) as exc:
            # A restarted game writes a new authenticated session file. Try it
            # once without replaying a write request.
            old = session
            self._session = None
            if self._adopt_existing():
                assert self._session is not None
                if self._session.get("pid") != old.get("pid") or self._session.get("token") != old.get("token"):
                    response = self._raw_rpc(self._session, method, params, timeout=timeout)
                    return self._unwrap(response)
            raise MCPUserError(
                "game_connection_lost",
                "Lost the connection to the game. The game may have closed or restarted; call uoc2_status to reconnect.",
                {"detail": str(exc)},
            ) from exc
        return self._unwrap(response)

    @staticmethod
    def _unwrap(response: dict[str, Any]) -> Any:
        if response.get("ok"):
            return response.get("value")
        error = response.get("error") or {}
        code = str(error.get("code") or error.get("type") or "game_error")
        message = str(error.get("message") or "The game bridge rejected the request.")
        raise BridgeError(code, message, error.get("details") or {})
