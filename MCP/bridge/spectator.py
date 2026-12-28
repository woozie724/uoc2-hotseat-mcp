"""Read-only local map controls while MCP plays a hotseat turn.

Keep the native world controller, its animation state and its renderer running.
Only the UI system's input and frame entry points on this instance are wrapped.
Never select a unit on the world widget: combat borrows view.sel_object.
"""

from __future__ import annotations

import time
from typing import Any


class Spectator:
    def __init__(self, app: Any, log, run_writes):
        self.app = app
        self.log = log
        self.run_writes = run_writes
        self.ui = app.sys
        self.original_input = self.ui._handle_event
        self.original_frame = self.ui._run_coroutines_and_signals
        self.seat = None
        self.context = None
        self.error = None
        self._reset()

    def install(self):
        # No class patches. If the second assignment fails restore the first.
        self.ui._run_coroutines_and_signals = self.frame
        try:
            self.ui._handle_event = self.handle_input
        except Exception:
            self.ui._run_coroutines_and_signals = self.original_frame
            raise

    def _reset(self):
        self.tips_press = None
        self.press = None
        self.anchor = None
        self.keys = {}
        self.manual_until = 0.0
        self.unit_id = None
        self.sheet_stamp = None
        self.show_info = False

    def _world(self):
        ctrl = getattr(getattr(self.app, "ctrl", None), "world_ctrl", None)
        if not self.seat or getattr(ctrl, "state", None) not in (
            "active.phasing", "active.phasing.animation",
        ):
            return None
        proxy = ctrl.game_proxy
        if (not proxy.hotseat or proxy.phasing_faction != self.seat
                or proxy.view_faction != self.seat or proxy.is_game_finished()
                or proxy.is_in_deployment_phase()):
            return None
        return ctrl

    def _sync(self):
        ctrl = self._world()
        key = None if ctrl is None else (
            id(ctrl), id(ctrl.game_proxy._game), self.seat, ctrl.game_proxy.turn,
        )
        if key != self.context:
            self._reset()
            self.context = key
            self.error = None
            if ctrl is not None:
                self.log(f"local spectator active for {self.seat} turn {ctrl.game_proxy.turn}")
        return ctrl

    def _fault(self, exc):
        message = f"{type(exc).__name__}: {exc}"
        if self.error != message:
            self.log("spectator: " + message)
            self.error = message
        # A failed panel redraw must not lose the key-up of a held camera
        # key. Keep movement tracking until release, blur or handoff.
        self.unit_id = self.sheet_stamp = None
        self.show_info = False

    def _modal(self):
        return getattr(self.ui, "_UISystem__modal_window", None) is not None

    def _tips(self):
        lookup = getattr(self.ui, "get_window_by_name", None)
        return lookup("game_tips") if lookup else None

    # Programmatic closes use the native static helper. The button signal
    # receiver requires a real sender and is reserved for native clicks.
    def _tips_input(self, ctrl, event):
        # Native UI widgets point directly to their containing Window.
        # Never pass map presses, shortcuts or other HUD buttons to the engine.
        name = event.name
        if name == "key_down" and event.sym == 27 and not event.repeat:
            if self._tips() is not None:
                self._cancel_motion(ctrl)
                ctrl._hide_tips()
                return True
        if self.press or name not in ("left_mouse_button_down", "left_mouse_button_up", "mouse_motion"):
            return False
        window = self._tips()
        if window is None:
            self.tips_press = None
            return False
        target = self.ui._find_target()
        over = target is window or getattr(target, "parent", None) is window
        if name == "left_mouse_button_down":
            self.tips_press = window if over else None
            return over
        held = self.tips_press is window
        if name == "left_mouse_button_up":
            self.tips_press = None
            # Deliver an outside release only to a guide control that still
            # owns native mouse capture, never to the map under the pointer.
            owner = getattr(self.ui, "_UISystem__mf_owner", None)
            captured = getattr(owner, "parent", None) is window and not owner.mouse_focus_release
            return held and (over or captured)
        return over

    def manual_camera(self):
        return bool(self.press or self.keys or self.unit_id is not None or time.monotonic() < self.manual_until)

    def status(self):
        return {
            "active": self._world() is not None and not self._modal(),
            "game_tips_open": self._world() is not None and self._tips() is not None,
            "inspecting_unit_id": self.unit_id,
            "auto_follow": not self.manual_camera(),
            "error": self.error,
        }

    def _take_camera(self, ctrl):
        if not self.keys:
            ctrl.widget.send_signal("camera.stop_move")
        self.manual_until = time.monotonic() + 5

    def _cancel_motion(self, ctrl):
        if self.keys or self.press:
            ctrl.widget.send_signal("camera.stop_move")
        self.keys.clear()
        self.press = self.anchor = None

    def _close_sheet(self):
        if self.unit_id is not None:
            self.unit_id = self.sheet_stamp = None
            self.show_info = True

    def _click(self, ctrl, pos):
        uid = ctrl.view.get_unit_at(pos)
        if uid is None or uid == self.unit_id:
            self._close_sheet()
        else:
            # Resolve again from visible units at display time. A hit on an
            # animating, removed or newly obscured model is not authorization.
            self.unit_id = int(uid)
            self.sheet_stamp = None
            self.show_info = False

    def _key(self, ctrl, event):
        if event.repeat:
            return
        if event.name == "key_up":
            down = self.keys.pop(event.sym, None)
            if down is not None:
                ctrl.widget.send_signal("event_fwd.key_up", event=down)
                self.manual_until = time.monotonic() + 5
            return
        if event.sym == 27:  # Escape
            self._cancel_motion(ctrl)
            self._close_sheet()
            self.manual_until = 0
            return
        bindings = self.app.settings.hotkeys.game
        key = (event.sym, event.mod) if event.mod else event.sym
        if any(key == getattr(bindings, "camera_" + name, None)
               for name in ("fwd", "back", "left", "right", "ccw", "cw")):
            self._take_camera(ctrl)
            self.keys[event.sym] = event
            ctrl.widget.send_signal("event_fwd.key_down", event=event)

    def _input(self, ctrl, event):
        name = event.name
        if name in ("key_down", "key_up"):
            self._key(ctrl, event)
        elif name == "mouse_wheel":
            self._take_camera(ctrl)
            ctrl.widget.send_signal("event_fwd.wheel", event=event)
        elif name == "right_mouse_button_down":
            self._cancel_motion(ctrl)
            self._close_sheet()
            self.manual_until = 0
        elif name == "left_mouse_button_down":
            if self.ui._find_target() is ctrl.widget:
                self._take_camera(ctrl)
                self.press = tuple(event.pos)
                self.anchor = None
        elif name == "mouse_motion" and self.press:
            x, y = self.press
            if self.anchor is None:
                if (event.pos[0] - x) ** 2 + (event.pos[1] - y) ** 2 < 16:
                    return
                self.anchor = ctrl.view.planar_position_2d(self.press)
            point = ctrl.view.planar_position_2d(event.pos)
            if point != self.anchor:
                ctrl.widget.send_signal("camera.move_ws", dir_ws=self.anchor - point)
        elif name == "left_mouse_button_up" and self.press:
            click = self.anchor is None
            self.press = self.anchor = None
            self.manual_until = time.monotonic() + 5
            if click and self.ui._find_target() is ctrl.widget:
                self._click(ctrl, event.pos)

    def handle_input(self, event):
        try:
            ctrl = self._sync()
            if ctrl is not None and not self._modal():
                # Consume other commands, including tool buttons, shortcuts
                # and controller input. OS quit/resize run in the native loop.
                if event.name in ("system_window_focus_lost", "system_window_cursor_leave"):
                    self.tips_press = None
                    self._cancel_motion(ctrl)
                elif self._tips_input(ctrl, event):
                    return self.original_input(event)
                elif ctrl.widget.in_state("*.selected"):
                    # An attachment can happen between a native selection
                    # and the next frame. Even stop_move emits camera.move.
                    return
                else:
                    self._input(ctrl, event)
                return
        except Exception as exc:
            self._fault(exc)
            if self.context is not None and not self._modal():
                return
        return self.original_input(event)

    def _refresh_sheet(self, ctrl):
        if self.unit_id is not None:
            proxy = ctrl.game_proxy
            stamp = (self.unit_id, proxy._game.ar_ord, ctrl.state)
            if stamp == self.sheet_stamp:
                return
            unit = next((u for u in proxy.get_visible_units()
                         if int(u.id) == self.unit_id and not getattr(u, "kia", False)), None)
            if unit is None:
                self._close_sheet()
            else:
                ctrl._show_sheets(unit=unit)
                self.sheet_stamp = stamp
        if self.show_info:
            ctrl._show_sheets(info=True)
            self.show_info = False

    def write(self, dispatch, method, params):
        ctrl = self._sync()
        if method == "close_game_tips":
            if ctrl is None or self._modal() or ctrl.state != "active.phasing":
                return {"closed": False, "reason": "requires_idle_agent_turn_without_modal"}
            if self._tips() is None:
                return {"closed": False, "reason": "already_closed"}
            if self.tips_press is not None:
                return {"closed": False, "reason": "human_using_guide"}
            ctrl._hide_tips()
            return {"closed": True}
        if ctrl is None or self._modal() or ctrl.state != "active.phasing":
            # Keep domain turn checks and idempotent retries intact.
            return dispatch(method, params)
        if (not ctrl.widget.in_state("view") or getattr(ctrl.view, "sel", None) is not None
                or getattr(ctrl.view, "sel_object", None) is not None):
            raise RuntimeError("Cannot start an action while the native map has a selection")
        if method == "end_turn":
            self._cancel_motion(ctrl)
            self._close_sheet()
            if self.show_info:
                self._refresh_sheet(ctrl)
            return dispatch(method, params)
        if not self.manual_camera():
            return dispatch(method, params)
        # Only suppress the pan at the start of this action. The engine still
        # schedules its animation, completion callback and view updates.
        previous = ctrl.PAN_CAMERA_IN_NONPHASING
        try:
            ctrl.PAN_CAMERA_IN_NONPHASING = False
            return dispatch(method, params)
        finally:
            ctrl.PAN_CAMERA_IN_NONPHASING = previous

    def frame(self):
        # Called after SDL input and before the engine iterates coroutines.
        # Leave the original animation/render loop and its errors untouched.
        try:
            ctrl = self._sync()
            if ctrl is not None:
                if self._modal():
                    self._cancel_motion(ctrl)
                elif (ctrl.state == "active.phasing" and not ctrl.widget.in_state("view")
                      and ctrl.widget.state not in ("disabled", "enabled")):
                    # Also handles attaching in the middle of a selected turn.
                    ctrl.widget.view_state()
        except Exception as exc:
            self._fault(exc)
        self.run_writes()
        try:
            ctrl = self._sync()
            if ctrl is not None and not self._modal():
                self._refresh_sheet(ctrl)
        except Exception as exc:
            self._fault(exc)
        return self.original_frame()
