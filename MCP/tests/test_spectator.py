"""Exercise the installed input and frame wrappers without a running game."""

import importlib.util
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock


ROOT = Path(__file__).resolve().parents[1]


class SpectatorTests(unittest.TestCase):
    def setUp(self):
        spec = importlib.util.spec_from_file_location("spectator_bridge_test", ROOT / "bridge/bridge.py")
        self.bridge = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.bridge)
        self.bridge._log = Mock()
        self.units = [NS(id=7, act_st=5), NS(id=9, act_st=3)]
        self.proxy = NS(
            hotseat=True, phasing_faction="allies", view_faction="allies", turn=1,
            _game=NS(ar_ord=4), is_game_finished=lambda: False,
            is_in_deployment_phase=lambda: False, get_visible_units=lambda: self.units,
        )
        self.view = NS(
            sel=None, sel_object=None, get_unit_at=Mock(return_value=7),
            planar_position_2d=lambda pos: pos[0],
        )
        self.widget = NS(
            state="view", in_state=lambda name: self.widget.state == name or (
                name == "*.selected" and self.widget.state.endswith(".selected")),
            send_signal=Mock(), view_state=Mock(side_effect=self.deselect),
        )
        self.ctrl = NS(
            game_proxy=self.proxy, state="active.phasing", view=self.view,
            widget=self.widget, PAN_CAMERA_IN_NONPHASING=True, _show_sheets=Mock(),
        )
        self.original_input, self.original_frame = Mock(), Mock()
        self.ui = NS(
            _handle_event=self.original_input, _run_coroutines_and_signals=self.original_frame,
            _find_target=lambda: self.widget, _UISystem__modal_window=None,
        )
        app = NS(
            sys=self.ui, ctrl=NS(world_ctrl=self.ctrl),
            settings=NS(hotkeys=NS(game=NS(camera_left=4, camera_cw=(5, 1)))),
        )
        self.bridge._game_app = lambda: app
        self.bridge._dispatch = Mock(return_value={"done": True})
        self.bridge._bind_spectator("allies")
        self.observer = self.bridge._SPECTATOR

    def deselect(self):
        self.widget.state = "view"
        self.view.sel = self.view.sel_object = None

    def event(self, name, pos=(10, 15), **kwargs):
        self.ui._handle_event(NS(name=name, pos=pos, **kwargs))

    def click(self):
        self.event("left_mouse_button_down")
        self.event("left_mouse_button_up")

    def frame(self):
        self.ui._run_coroutines_and_signals()

    def submit(self, method="execute_action"):
        job = dict(method=method, params={"seat": "allies"}, deadline=time.monotonic() + 10,
                   event=threading.Event())
        self.bridge._WORK_QUEUE.put(job)
        self.bridge._drain_pending_calls()
        return job

    def tips(self):
        window = NS(name="game_tips")
        self.ui.get_window_by_name = lambda name: window if name == "game_tips" else None
        # The native signal decorator reads kwargs["sender"] before
        # invoking its handler. A plain permissive mock hid this in 0.7.1.
        def receiver(**kwargs):
            kwargs["sender"].get_full_name()
            self.ctrl._hide_tips()
        self.ctrl.slot_game_world_tips_close = Mock(side_effect=receiver)
        self.ctrl._hide_tips = Mock()
        return window

    def test_programmatic_closes_do_not_invoke_button_receiver(self):
        self.tips()
        self.event("key_down", sym=27, mod=0, repeat=0)
        self.assertIsNone(self.observer.error)
        job = self.submit("close_game_tips")
        self.frame()
        self.assertTrue(job["result"]["ok"], job["result"])
        self.assertTrue(job["result"]["value"]["closed"])
        self.ctrl.slot_game_world_tips_close.assert_not_called()
        self.assertEqual(self.ctrl._hide_tips.call_count, 2)

    def test_guide_clicks_only(self):
        window = self.tips()
        self.ui._find_target = lambda: NS(parent=window)
        self.event("mouse_motion")
        self.click()
        self.assertEqual(self.original_input.call_count, 3)
        self.ui._find_target = lambda: NS(parent=NS(name="orders"))
        self.click()
        self.assertEqual(self.original_input.call_count, 3)
        self.view.get_unit_at.assert_not_called()
        self.event("key_down", sym=27, mod=0, repeat=0)
        self.ctrl._hide_tips.assert_called_once_with()

    def test_close_only_guide_at_frame(self):
        self.tips()
        self.assertTrue(self.observer.status()["game_tips_open"])
        job = self.submit("close_game_tips")
        self.ctrl._hide_tips.assert_not_called()
        self.frame()
        self.assertTrue(job["result"]["value"]["closed"])
        self.ctrl._hide_tips.assert_called_once_with()
        self.bridge._dispatch.assert_not_called()
        self.assertEqual(self.proxy._game.ar_ord, 4)

    def test_close_blocked_for_modal_handoff_animation_and_no_guide(self):
        self.tips()
        for state in ("modal", "human", "animation", "absent"):
            self.ui._UISystem__modal_window = object() if state == "modal" else None
            self.proxy.phasing_faction = "axis" if state == "human" else "allies"
            self.ctrl.state = "active.phasing.animation" if state == "animation" else "active.phasing"
            if state == "absent":
                self.ui.get_window_by_name = lambda name: None
            job = self.submit("close_game_tips")
            self.frame()
            self.assertFalse(job["result"]["value"]["closed"])
        self.ctrl._hide_tips.assert_not_called()

    def test_inspect_during_animation_and_refresh_after_damage(self):
        self.ctrl.state = "active.phasing.animation"
        temporary = self.view.sel_object = object()
        self.click()
        self.frame()
        self.ctrl._show_sheets.assert_called_once_with(unit=self.units[0])
        self.frame()
        self.ctrl._show_sheets.assert_called_once()
        self.assertIsNone(self.view.sel)
        self.assertIs(self.view.sel_object, temporary)
        self.widget.view_state.assert_not_called()
        self.proxy._game.ar_ord += 1
        self.units[0] = NS(id=7, act_st=1)
        self.frame()
        self.ctrl._show_sheets.assert_called_with(unit=self.units[0])
        self.view.get_unit_at.return_value = 9
        self.click()
        self.frame()
        self.ctrl._show_sheets.assert_called_with(unit=self.units[1])
        self.units.pop()
        self.proxy._game.ar_ord += 1
        self.frame()
        self.ctrl._show_sheets.assert_called_with(info=True)
        self.assertIsNone(self.observer.unit_id)
        self.assertEqual(self.original_frame.call_count, 5)
        self.original_input.assert_not_called()

    def test_invisible_and_kia_units_are_never_displayed(self):
        self.units[0].kia = True
        for uid in (7, 999):
            self.view.get_unit_at.return_value = uid
            self.click()
            self.frame()
            self.assertIsNone(self.observer.unit_id)
        self.assertTrue(all(call.kwargs == {"info": True} for call in self.ctrl._show_sheets.call_args_list))

    def test_drag_zoom_key_controls_and_focus_loss(self):
        self.event("left_mouse_button_down")
        self.event("mouse_motion", (22, 15))
        self.widget.send_signal.assert_called_with("camera.move_ws", dir_ws=-12)
        self.event("left_mouse_button_up")
        self.view.get_unit_at.assert_not_called()
        self.event("mouse_wheel", fwd=True)
        self.assertEqual(self.widget.send_signal.call_args.args, ("event_fwd.wheel",))
        self.event("key_down", sym=5, mod=1, repeat=0)
        self.assertIn(5, self.observer.keys)
        self.event("key_up", sym=5, mod=0, repeat=0)
        self.assertEqual(self.widget.send_signal.call_args.args, ("event_fwd.key_up",))
        self.event("key_down", sym=4, mod=0, repeat=0)
        self.event("system_window_focus_lost")
        self.widget.send_signal.assert_called_with("camera.stop_move")
        self.assertFalse(self.observer.keys)
        self.assertFalse(self.observer.status()["auto_follow"])
        self.observer.manual_until = time.monotonic() - 1
        self.assertTrue(self.observer.status()["auto_follow"])
        self.original_input.assert_not_called()

    def test_order_buttons_other_shortcuts_and_controller_blocked(self):
        self.ui._find_target = lambda: "end turn button"
        self.click()
        self.event("key_down", sym=13, mod=0, repeat=0)
        self.event("controller_button_down")
        self.event("right_mouse_button_down")
        self.original_input.assert_not_called()
        self.widget.send_signal.assert_not_called()
        self.view.get_unit_at.assert_not_called()
        self.bridge._dispatch.assert_not_called()

    def test_handoff_modal_and_non_hotseat_keep_normal_controls(self):
        self.click()
        self.frame()
        self.ui._UISystem__modal_window = object()
        self.event("key_down")
        self.assertFalse(self.observer.status()["active"])
        self.ui._UISystem__modal_window = None
        self.proxy.phasing_faction = "axis"
        self.event("left_mouse_button_down")
        self.assertIsNone(self.observer.unit_id)
        self.proxy.phasing_faction = "allies"
        self.ctrl.state = "active.deployment"
        self.event("left_mouse_button_down")
        self.ctrl.state = "active.phasing"
        self.proxy.hotseat = False
        self.event("left_mouse_button_down")
        self.assertEqual(self.original_input.call_count, 4)

    def test_existing_selection_cleared_before_first_camera_signal(self):
        self.widget.state = "view.selected"
        self.view.sel = self.view.sel_object = object()
        self.event("mouse_wheel", fwd=True)
        self.widget.send_signal.assert_not_called()
        self.frame()
        self.widget.view_state.assert_called_once()
        self.assertIsNone(self.view.sel)
        self.event("mouse_wheel", fwd=True)
        self.assertEqual(self.widget.send_signal.call_args.args, ("event_fwd.wheel",))

    def test_write_during_click_runs_only_at_frame_and_preserves_animation(self):
        self.event("left_mouse_button_down")
        job = self.submit()
        self.assertFalse(job["event"].is_set())
        self.event("left_mouse_button_up")
        self.bridge._dispatch.assert_not_called()
        pans = []
        self.ctrl._play_action_animation = Mock(return_value=(123, None))
        self.ctrl._switch_state = Mock()
        play = self.bridge._domain()._start_native_action_animation

        def perform(method, params):
            pans.append(self.ctrl.PAN_CAMERA_IN_NONPHASING)
            self.assertIsNone(self.view.sel)
            return play(self.ctrl, NS(ar_type="combat"), NS(), {})

        self.bridge._dispatch.side_effect = perform
        self.frame()
        self.assertTrue(job["event"].is_set())
        self.assertTrue(job["result"]["value"]["played"])
        self.ctrl._switch_state.assert_called_once_with(".animation", wait=123, anm_callback=None)
        self.assertTrue(self.ctrl.PAN_CAMERA_IN_NONPHASING)
        self.event("key_down", sym=27, mod=0, repeat=0)
        self.submit()
        self.frame()
        self.assertEqual(pans, [False, True])
        self.assertEqual(self.original_frame.call_count, 2)

    def test_failed_write_restores_camera_and_keeps_rendering(self):
        self.click()
        self.bridge._dispatch.side_effect = RuntimeError("rejected")
        job = self.submit()
        self.frame()
        self.assertFalse(job["result"]["ok"])
        self.assertTrue(self.ctrl.PAN_CAMERA_IN_NONPHASING)
        self.original_frame.assert_called_once()
        self.assertEqual(self.observer.unit_id, 7)

    def test_stale_selection_or_expired_job_cannot_apply(self):
        self.view.sel = object()
        job = self.submit()
        self.frame()
        self.assertFalse(job["result"]["ok"])
        self.view.sel = None
        job = self.submit()
        job["deadline"] = 0
        self.frame()
        self.assertEqual(job["result"]["error"]["type"], "TimeoutError")
        self.bridge._dispatch.assert_not_called()

    def test_end_turn_releases_camera_and_sheet_before_native_handoff(self):
        self.click()
        self.frame()
        self.event("key_down", sym=4, mod=0, repeat=0)
        job = self.submit("end_turn")
        self.frame()
        self.assertTrue(job["result"]["ok"])
        self.assertFalse(self.observer.keys)
        self.assertIsNone(self.observer.unit_id)
        self.ctrl._show_sheets.assert_called_with(info=True)
        self.widget.send_signal.assert_called_with("camera.stop_move")

    def test_inspection_error_does_not_forward_click_or_break_frame(self):
        self.ctrl._show_sheets.side_effect = RuntimeError("missing sheet")
        self.click()
        self.frame()
        self.assertIn("missing sheet", self.observer.status()["error"])
        self.original_input.assert_not_called()
        self.original_frame.assert_called_once()
