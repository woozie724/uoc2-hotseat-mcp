"""Offline contract tests for hotseat overlay and draft queries."""
import json
import unittest
from types import SimpleNamespace as Obj
from unittest.mock import Mock, patch

from bridge import domain as d
from uoc2_mcp.server import MCPServer


class SupportTests(unittest.TestCase):
    def setUp(self):
        self.ship = Obj(id=3, type="bb", faction="a", uv=(0, 2), turns_left=2,
                        is_active=True, target_uvs={(2, 3), (3, 4)})
        self.ships = [self.ship]
        self.unit = Obj(id=10, faction="a", hq_id=6, uv=(2, 3))
        self.view = Obj(turn=8, phase=0, viewer_id=0, view_faction="a",
                        get_visible_units=lambda: [self.unit],
                        get_visible_hqs=lambda: [Obj(id=6, faction="a"), Obj(id=7, faction="b")],
                        get_visible_prepositioned_assets=lambda faction: iter(self.ships))
        turn = patch.object(d, "_require_agent_turn", return_value=(None, self.view))
        turn.start()
        self.addCleanup(turn.stop)

    def query(self, section, **kwargs):
        result = d.get_support(None, "a", dict(section=section, **kwargs))
        json.dumps(result)
        return result

    def test_expiry_and_overlaps(self):
        self.ships.extend([Obj(**{**vars(self.ship), "id": 4, "turns_left": 1}),
                           Obj(type="lci"), Obj(type="bb", is_active=False)])
        notice = {}
        d._naval_notice(self.view, notice)
        self.assertNotIn("coverage", notice["naval_defense"][0])
        first, last = self.query("naval", bbox=[2, 3, 2, 3])["assets"]
        self.assertEqual(first["coverage"], [[2, 3]])
        self.assertEqual((first["last_active_turn"], first["withdrawal_turn"]), (9, 10))
        self.assertEqual(last["withdrawal_turn"], 9)
        self.assertEqual(len(d._cover(self.view, (2, 3), "a")), 2)
        self.assertEqual(d._cover(self.view, (2, 3), "b"), [])
        self.ship.turns_left = 0
        self.assertEqual(len(self.query("naval")["assets"]), 1)
        with self.assertRaises(d.DomainError):
            self.query("naval", bbox=[3, 4, 1, 1])

    def test_movement(self):
        self.view._game = Obj(get_faction_phase=lambda f: 0,
                              hq_routes=[Obj(get_hq_area=lambda hid: {(2, 3)})])
        self.assertEqual(self.query("hq_range", hq_id=6)["coverage"], [[2, 3]])
        with self.assertRaises(d.DomainError):
            self.query("hq_range", hq_id=7)
        result = d._preview_support(self.view, self.unit, (3, 4))
        self.assertIs(result["in_current_hq_range_at_destination"], False)
        self.assertEqual(result["naval_defense_at_destination"][0]["withdrawal_turn"], 10)

    def test_forecasts(self):
        self.ship.faction = "b"
        self.view.get_visible_units = lambda: [Obj(id=11, faction="b", uv=(2, 3))]
        self.view.get_unit_id_at_card_position = lambda pos: 20 + pos
        for kind in ("para_drop", "tactical_para_drop", "tactical_naval_assault"):
            fn = Mock(return_value=Obj(naval_defensive_fire=3, combat_shifts={"naval_guns": -2}, dfe_killed=1))
            setattr(self.view, kind + "_odds", fn)
            action = dict(kind=kind, to=[2, 3], unit_id=10, card_position=1)
            with patch.object(d, "_special_match", return_value={"public": action}):
                result = d.preview_action(None, "a", action)
            fn.assert_called_once_with(10 if kind == "para_drop" else 21, 11)
            forecast = d._combat_forecast_brief(result["explanation"])
            self.assertEqual(forecast["naval_defense"]["shift"], -2)
            self.assertEqual(forecast["naval_defense"]["turns_left"], 2)
            self.assertFalse(d._landing_preview(None, self.view, dict(action, to=[4, 5]))["combat_preview_available"])
            self.assertEqual(fn.call_count, 1)

    def test_supply_overlay(self):
        uv = (1, 1)
        self.view.get_visible_supply_hubs = lambda: [Obj(faction="a", uv=uv)]
        self.view.get_enemy_visible_supply_sources = lambda: [Obj(uv=uv)]
        proxy = Obj(get_num_trucks=lambda p: 1, select_source=Mock(), select_hub=Mock(),
                    supply_hub_field=lambda p, n: {uv: (1, 0)}, supply_source_area=lambda p: {uv},
                    get_supply_values=lambda deploy_uvs: {"uvs_selected": {uv: (1, 0)}})
        self.view.get_supply_proxy = Mock(return_value=proxy)
        self.assertEqual(self.query("hub", uv=uv)["coverage"], [[1, 1]])
        with self.assertRaises(d.DomainError):
            self.query("hub", uv=uv, side="enemy")
        self.assertEqual(self.query("source", uv=uv, side="enemy")["selected_cells"], [[1, 1, [1, 0]]])
        self.view.get_supply_proxy.assert_called_with(phase=1, for_real=False)

    def test_draft_read_only(self):
        def draft(phase, for_real):
            proxy = Obj(available_trucks=[1, 0, 0, 0])
            proxy.get_num_trucks = lambda uv: 1 - proxy.available_trucks[0]
            proxy.add_truck = lambda uv: proxy.available_trucks.__setitem__(0, 0)
            proxy.get_current_supply_router = lambda: Obj(
                _calc_field=lambda: {(2, 3): (1, 0)} if proxy.available_trucks[0] == 0 else {(5, 6): (2, 0)})
            return proxy
        self.view.get_supply_proxy = draft
        self.view.action_set_trucks = Mock()
        action = {"changes": [{"uv": [1, 2], "delta": 1}], "bbox": [2, 3, 2, 3]}
        for _ in range(2):
            sim = d._preview_set_trucks(self.view, action)["simulation"]
            self.assertTrue(sim["available"], sim)
            self.assertEqual(sim["gained_unit_ids"], [10])
            self.assertEqual(sim["lost_hex_count"], 1)
            self.assertEqual(sim["cells"], [[2, 3, None, [1, 0]]])
        self.view.action_set_trucks.assert_not_called()

    def test_menus(self):
        self.view.briefing_info = lambda: Obj(scenario_len=12, situation_brief="s")
        self.assertEqual(self.query("briefing")["briefing"]["situation"], "s")
        group = Obj(delay=3, iter_data=lambda: [Obj(n=5)])
        self.view.hq_deploy_all_turns = lambda hid: [group]
        self.assertEqual(self.query("pool")["headquarters"][0]["items"][0]["turn"], 11)
        self.view.enroute_unit_view_object = Mock(return_value=self.unit)
        with patch.object(d, "_enroute_inventory", return_value={"units": [{"id": 10}], "enemy_units": []}):
            sheet = self.query("arrivals")["units"][0]["sheet"]
            self.assertNotIn("uv", sheet)
            with self.assertRaises(d.DomainError):
                self.query("arrivals", unit_id=99)
            self.view.enroute_unit_view_object.assert_called_once_with(10)

    def test_protocol(self):
        server = MCPServer("allies", auto_launch=False, observe=False)
        server._rpc_game = Mock(return_value={"assets": []})
        result = server._call_tool_unlogged("uoc2_get_support", {"section": "naval", "seat": "axis"})
        self.assertFalse(result["isError"])
        server._rpc_game.assert_called_once_with("get_support", {"section": "naval"}, timeout=45)
