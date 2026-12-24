"""Pure-Python tests for strategic (theater asset, card, security-unit) options."""

from __future__ import annotations

import importlib.util
import sys
import types
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
DOMAIN_PATH = ROOT / "bridge" / "domain.py"


def load_domain():
    spec = importlib.util.spec_from_file_location("_uoc2_mcp_strategic_domain_test", DOMAIN_PATH)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module.__dict__


D = load_domain()


class FakeLocale:
    def get(self, key, *args):
        return f"name:{key}"

    def has_str_id(self, key):
        return str(key).startswith("id_")


APP = types.SimpleNamespace(locale=FakeLocale())


def unit(uid: int, faction: str, uv: tuple[int, int], name: str | None = None):
    return types.SimpleNamespace(
        id=uid,
        faction=faction,
        uv=uv,
        name_brief=name or f"unit-{uid}",
        name_full=name or f"unit-{uid}",
        type="fake_type",
        hq_id=None,
        act_st=4,
        max_st=4,
        sup_st=0,
        mp=4,
        move=4,
        entr=0,
        exp=0,
        xp=0,
    )


class AssetView:
    view_faction = "axis"
    view = "agent_view"

    def __init__(self):
        self.units = {
            1: unit(1, "axis", (5, 5)),
            2: unit(2, "allies", (6, 6), "enemy"),
            99: unit(99, "allies", (90, 90), "out-of-range enemy"),
            5: unit(5, "axis", (7, 7)),
            6: unit(6, "axis", (8, 8)),
        }
        self.deck = None

    def get_theater_assets(self):
        return [
            types.SimpleNamespace(asset="air_attack", remaining_uses_turn=1, remaining_uses_total=None, uses_per_turn=1),
            types.SimpleNamespace(asset="saturation_strike", remaining_uses_turn=0, remaining_uses_total=1, uses_per_turn=1),
            types.SimpleNamespace(asset="flying_artillery", remaining_uses_turn=1, remaining_uses_total=1, uses_per_turn=1),
            types.SimpleNamespace(asset="naval_bombardment", remaining_uses_turn=1, remaining_uses_total=1, uses_per_turn=1),
            types.SimpleNamespace(asset="air_supply", remaining_uses_turn=1, remaining_uses_total=None, uses_per_turn=1),
            types.SimpleNamespace(asset="long_range_recon", remaining_uses_turn=1, remaining_uses_total=2, uses_per_turn=1),
            types.SimpleNamespace(asset="precision_bombing", remaining_uses_turn=1, remaining_uses_total=None, uses_per_turn=1),
        ]

    def get_air_attackable_units(self, attack_type):
        if attack_type == "naval_bombardment":
            # The generic helper lists all visible non-phasing units; it is
            # NOT the range-aware naval target list.
            return [2, 99]
        if attack_type in {"air_attack", "saturation_strike", "flying_artillery"}:
            return [2]
        return []

    def get_naval_bombardment_units(self):
        return [2]

    def get_air_suppliable_units(self):
        return [1]

    def get_unit(self, uid):
        return self.units.get(int(uid))

    def get_visible_units(self):
        return list(self.units.values())

    def get_terrain_data(self):
        return {(1, 1): {}, (2, 2): {}, (3, 3): {}, (4, 4): {}}

    def is_long_range_recon_position(self, uv):
        return tuple(uv) in {(2, 2), (3, 3)}

    def get_precision_bombing_positions(self):
        return types.SimpleNamespace(bridges={(10, 11, 1): object()}, supply_hubs={(12, 13)})

    def get_visible_prepositioned_assets(self, faction=None):
        return [
            types.SimpleNamespace(id=1, type="lci", is_active=True, unit_id=5, target_uvs=[(7, 7), (8, 8)], faction="axis"),
            types.SimpleNamespace(id=2, type="para_plane", is_active=True, unit_id=6, target_uvs=[], faction="axis"),
            types.SimpleNamespace(id=3, type="lci", is_active=False, unit_id=5, target_uvs=[(99, 99)], faction="axis"),
        ]

    def get_unit_id_at(self, uv):
        return None

    def get_pp_asset_unit(self, ppa):
        return self.units.get(int(ppa.unit_id))

    def enroute_hqs_all_turns(self, is_phasing):
        return types.SimpleNamespace(iter_data=lambda: iter(()))

    def enroute_units_all_turns(self, is_phasing):
        return types.SimpleNamespace(iter_data=lambda: iter(()))

    def para_drop_positions(self):
        return [(14, 15), (16, 17)]

    def get_deck_proxy(self):
        return self.deck


class Card:
    def __init__(self, position, meta_type, *, used=False, unit_id=None):
        self.position = position
        self.meta_type = meta_type
        self.used = used
        self.unit_id = unit_id
        self.title = "id_card_" + meta_type
        self.subtitle = "id_card_sub"
        self.description = "id_card_desc"
        self.faction = "axis"
        self.reward = "immediate"
        self.theater_asset = None
        self.has_unit = meta_type in {"tactical_para", "tactical_naval_assault", "divisional_para"}
        self.persistent = False
        self.cost = 10
        self.recoup = 5


class FakeDeck:
    use_possible = True

    def __init__(self):
        self.slots = [None] * 12
        values = {
            1: Card(1, "air_attack"),
            2: Card(2, "truck"),
            3: Card(3, "power_hq"),
            4: Card(4, "store"),
            5: Card(5, "espionage"),
            6: Card(6, "arty_prep"),
            7: Card(7, "sabotage"),
            8: Card(8, "tactical_para", unit_id=41),
            9: Card(9, "tactical_naval_assault", unit_id=42),
            10: Card(10, "air_supply", used=True),
        }
        for position, card in values.items():
            self.slots[position - 1] = card

    def get_player_cards(self):
        return list(self.slots)

    def get_card_deck_limit(self):
        return len(self.slots)

    def get_card_at_position(self, position):
        return self.slots[int(position) - 1]

    def get_special_use_count(self, position):
        if self.get_card_at_position(position).meta_type == "truck":
            return 1
        if self.get_card_at_position(position).meta_type == "power_hq":
            return 1
        return 0

    def get_special_use_info(self, position, target_index):
        meta = self.get_card_at_position(position).meta_type
        if target_index != 1:
            raise IndexError
        return (21 if meta == "truck" else 22, "HQ")

    def get_store_cards(self):
        return [None] * 5


class CardView(AssetView):
    def __init__(self):
        super().__init__()
        self.deck = FakeDeck()

    def can_play_card_arty_prep(self):
        return True

    def get_sabotage_positions(self):
        return types.SimpleNamespace(bridges={(7, 8, 1): object()}, supply_hubs={(9, 10)})

    def get_tactical_naval_positions(self):
        return {
            (20, 21): "naval_assault",
            (22, 23): "naval_landing",
            (24, 25): "naval_in_fow",
            (26, 27): "naval_landing_not_possible",
        }

    def get_unit_id_at(self, uv):
        return 2 if tuple(uv) == (20, 21) else None


class SecurityView(AssetView):
    def hq_security_unit_steps(self, hid):
        return {"german": 2, "italian": 0}

    def get_security_unit_next_names(self, nationality):
        return ("brief-" + nationality, "full-" + nationality)

    def get_security_unit_type(self, nationality):
        return "ger_inf_39"

    def hq_security_unit_uvs(self, hid, steps):
        return {(1, 2), (3, 4)} if steps == 1 else {(1, 2)}


class AssaultView(AssetView):
    """Landing craft targeting an empty hex, an enemy hex and an own hex."""

    def __init__(self):
        super().__init__()
        self.units[5].exp = 2
        self.units[5].xp = 2
        self.occupants = {(1, 1): None, (6, 6): 2, (7, 7): 5}
        self.assault_units = {
            101: self.units[5],
            102: types.SimpleNamespace(**{**vars(self.units[6]), "weak": True}),
            103: types.SimpleNamespace(**{**vars(self.units[6]), "exp": 0}),
        }

    def get_visible_prepositioned_assets(self, faction=None):
        def ppa(asset_id, unit_id, target):
            return types.SimpleNamespace(
                id=asset_id, type="lci", is_active=True, unit=None, unit_id=unit_id,
                target_uvs=[target], faction="axis",
            )

        return [
            ppa(101, 5, (1, 1)),
            ppa(101, 5, (6, 6)),
            ppa(101, 5, (7, 7)),
            ppa(102, 6, (6, 6)),
            ppa(103, 6, (6, 6)),
        ]

    def get_unit_id_at(self, uv):
        return self.occupants.get(tuple(uv))

    def get_pp_asset_unit(self, ppa):
        return self.assault_units[int(ppa.id)]


class StrategicOptionTests(unittest.TestCase):
    def setUp(self):
        self.view = AssetView()
        self.internal, self.unsupported, self.context = D["_special_internal_options"](APP, self.view)
        self.assets = [item for item in self.internal if item["group"] == "theater_assets"]
        self.prep = [item for item in self.internal if item["group"] == "prepositioned"]

    def public(self, items):
        return [item["public"] for item in items]

    def test_asset_target_lists_and_remaining_uses_are_honoured(self):
        self.assertEqual(self.unsupported, [])
        kinds = [p["kind"] for p in self.public(self.assets)]
        self.assertEqual(kinds.count("air_attack"), 1)
        self.assertEqual(kinds.count("flying_artillery"), 1)
        self.assertEqual(kinds.count("naval_bombardment"), 1)
        self.assertEqual(kinds.count("saturation_strike"), 0)  # no uses left this turn
        self.assertEqual(kinds.count("air_supply"), 1)
        self.assertEqual([p["to"] for p in self.public(self.assets) if p["kind"] == "long_range_recon"], [[2, 2], [3, 3]])
        precision = [p for p in self.public(self.assets) if p["kind"] == "precision_bombing"]
        self.assertIn({"kind": "precision_bombing", "uvt": [10, 11, 1]}, precision)
        self.assertIn({"kind": "precision_bombing", "uv": [12, 13]}, precision)
        self.assertIn({"kind": "air_attack", "target_id": 2}, [
            {k: p[k] for k in ("kind", "target_id")} for p in self.public(self.assets) if p["kind"] == "air_attack"
        ])
        self.assertEqual(self.context["theater_assets"][1]["remaining_uses_turn"], 0)

    def test_prepositioned_lci_and_para_plane_generate_positional_actions(self):
        public = self.public(self.prep)
        self.assertEqual(
            {(p["kind"], p["unit_id"], tuple(p["to"])) for p in public},
            {
                ("naval_landing", 5, (7, 7)),
                ("naval_landing", 5, (8, 8)),
                ("para_drop", 6, (14, 15)),
                ("para_drop", 6, (16, 17)),
            },
        )
        landing = next(item for item in self.prep if item["public"]["to"] == [7, 7])
        self.assertEqual(landing["fn_name"], "action_naval_landing")
        self.assertEqual(landing["args"], (5, (7, 7)))

    def test_lci_uses_assault_for_occupied_enemy_hex_not_landing(self):
        view = AssaultView()
        internal, unsupported, context = D["_special_internal_options"](APP, view)
        self.assertEqual(unsupported, [])
        sea = [item for item in internal if item["group"] == "prepositioned" and item["public"]["kind"] in {"naval_landing", "naval_assault"}]
        self.assertEqual(
            [(item["public"]["kind"], item["public"]["unit_id"], tuple(item["public"]["to"])) for item in sea],
            [("naval_landing", 5, (1, 1)), ("naval_assault", 5, (6, 6))],
        )
        assault = sea[1]
        self.assertEqual(assault["fn_name"], "action_naval_assault")
        self.assertEqual(assault["args"], (5, 2))
        self.assertEqual(assault["public"]["target_id"], 2)
        self.assertEqual(assault["public"]["source_asset_id"], 101)
        self.assertIn("target_name", assault["public"])
        # No landing option for the enemy hex, and no assault option when the
        # embarked unit is weak or green. The own-occupied hex yields neither.
        self.assertFalse(any(item["public"]["kind"] == "naval_landing" and item["public"]["to"] == [6, 6] for item in sea))
        self.assertFalse(any(item["public"]["unit_id"] == 6 for item in sea))
        self.assertFalse(any(item["public"]["to"] == [7, 7] for item in sea))
        self.assertTrue(any(p["unit_name"] == "unit-5" for p in context["prepositioned_assets"]))

    def test_naval_assault_accepts_normalised_public_fields(self):
        lookup = D["_normalise_special_lookup"](
            "naval_assault", {"kind": "naval_assault", "unit_id": "239", "target_id": "559"}
        )
        self.assertEqual(lookup, {"kind": "naval_assault", "unit_id": 239, "target_id": 559})

    def test_all_card_meta_types_map_to_the_native_action_shapes(self):
        view = CardView()
        internal, unsupported, context = D["_special_internal_options"](APP, view)
        cards = [item for item in internal if item["group"] == "cards"]
        public = self.public(cards)
        kinds = [p["kind"] for p in public]
        self.assertEqual(unsupported, [])
        self.assertEqual(len(context["cards_in_hand"]), 10)
        self.assertIn({"kind": "play_card", "card_position": 1}, public)
        self.assertIn({"kind": "card_truck", "card_position": 2, "hq_id": 21}, public)
        self.assertIn({"kind": "power_hq", "card_position": 3, "hq_id": 22}, public)
        self.assertIn({"kind": "card_elite_store", "card_position": 4}, public)
        self.assertIn({"kind": "card_espionage", "card_position": 5}, public)
        self.assertIn({"kind": "card_arty_prep", "card_position": 6}, public)
        self.assertIn({"kind": "card_sabotage", "card_position": 7, "uvt": [7, 8, 1]}, public)
        self.assertIn({"kind": "card_sabotage", "card_position": 7, "uv": [9, 10]}, public)
        para = [p for p in public if p["kind"] == "tactical_para_drop"]
        self.assertEqual({tuple(p["to"]) for p in para}, {(14, 15), (16, 17)})
        self.assertTrue(all(p["card_position"] == 8 for p in para))
        self.assertIn({"kind": "tactical_naval_assault", "card_position": 9, "target_id": 2, "to": [20, 21]}, public)
        self.assertIn({"kind": "tactical_naval_landing", "card_position": 9, "to": [22, 23]}, public)
        self.assertIn({"kind": "tactical_naval_in_fow", "card_position": 9, "to": [24, 25]}, public)
        self.assertNotIn([26, 27], [p.get("to") for p in public])
        # A used card cannot be played again, nor recouped as an unused card.
        self.assertNotIn(10, [p["card_position"] for p in public if p["kind"] == "play_card"])
        self.assertEqual(sum(p["kind"] == "recoup_card" for p in public), 9)
        self.assertEqual(sum(p["kind"] == "change_card_position" for p in public), 20)
        self.assertTrue(kinds.count("play_card") == 1)

    def test_card_sabotage_targets_are_matched_by_kind_and_coordinates(self):
        view = CardView()
        uv_item = D["_special_match"](APP, view, {"kind": "card_sabotage", "card_position": 7, "uv": [9, 10]})
        self.assertEqual(uv_item["fn_name"], "action_card_sabotage")
        self.assertEqual(uv_item["args"], (7, (9, 10), None))
        uvt_item = D["_special_match"](APP, view, {"kind": "card_sabotage", "card_position": 7, "uvt": [7, 8, 1]})
        self.assertEqual(uvt_item["args"], (7, None, (7, 8, 1)))
        with self.assertRaises(D["DomainError"]) as both:
            D["_special_match"](APP, view, {"kind": "card_sabotage", "card_position": 7, "uv": [9, 10], "uvt": [7, 8, 1]})
        self.assertEqual(both.exception.code, "invalid_argument")
        with self.assertRaises(D["DomainError"]) as missing:
            D["_special_match"](APP, view, {"kind": "card_sabotage", "card_position": 7})
        self.assertEqual(missing.exception.code, "invalid_argument")

    def test_precision_bombing_uv_and_uvt_dispatch_source_forms(self):
        hub = D["_special_match"](APP, self.view, {"kind": "precision_bombing", "uv": [12, 13]})
        self.assertEqual(hub["fn_name"], "action_precision_bombing")
        self.assertEqual(hub["args"], ((12, 13), None))
        bridge = D["_special_match"](APP, self.view, {"kind": "precision_bombing", "uvt": [10, 11, 1]})
        self.assertEqual(bridge["args"], (None, (10, 11, 1)))
        with self.assertRaises(D["DomainError"]) as missing:
            D["_special_match"](APP, self.view, {"kind": "precision_bombing"})
        self.assertEqual(missing.exception.code, "invalid_argument")

    def test_air_and_supply_dispatches_use_native_target_arguments(self):
        air = D["_special_match"](APP, self.view, {"kind": "air_attack", "target_id": 2})
        self.assertEqual((air["fn_name"], air["args"]), ("action_air_attack", (2,)))
        supply = D["_special_match"](APP, self.view, {"kind": "air_supply", "unit_id": 1})
        self.assertEqual((supply["fn_name"], supply["args"]), ("action_air_supply", (1,)))
        recon = D["_special_match"](APP, self.view, {"kind": "long_range_recon", "to": [3, 3]})
        self.assertEqual((recon["fn_name"], recon["args"]), ("action_long_range_recon", ((3, 3),)))
        with self.assertRaises(D["DomainError"]) as caught:
            D["_special_match"](APP, self.view, {"kind": "long_range_recon", "to": [4, 4]})
        self.assertEqual(caught.exception.code, "illegal_action")


class SecurityUnitTests(unittest.TestCase):
    def setUp(self):
        self.view = SecurityView()
        self.internal, self.unsupported = D["_security_unit_internal_options"](
            self.view, 1, types.SimpleNamespace(cost=2)
        )

    def test_steps_nationalities_and_locations_expand_into_actions(self):
        self.assertEqual(self.unsupported, [])
        self.assertEqual(len(self.internal), 3)
        by_steps = {}
        for item in self.internal:
            by_steps.setdefault(item["public"]["steps"], []).append(item)
        self.assertEqual(len(by_steps[1]), 2)
        self.assertEqual(len(by_steps[2]), 1)
        first = by_steps[1][0]
        self.assertEqual(first["fn_name"], "action_security_unit")
        self.assertEqual(first["public"]["nationality"], "german")
        self.assertEqual(first["public"]["unit_type"], "ger_inf_39")
        self.assertEqual(first["public"]["cp_cost"], 2)
        self.assertNotIn("name_brief", first["public"])
        self.assertEqual(first["args"][0], 1)
        self.assertEqual(first["args"][1], "german")
        self.assertEqual(first["args"][3], 1)
        self.assertEqual(first["args"][4:], ("brief-german", "full-german"))

    def test_security_lookup_normalises_steps_and_location(self):
        public = self.internal[0]["public"]
        lookup = D["_normalise_hq_lookup"]("security_unit", {**public, "hq_id": "1", "to": ["1", "2"]})
        self.assertEqual(lookup["steps"], 1)
        self.assertEqual(lookup["hq_id"], 1)
        self.assertEqual(lookup["to"], [1, 2])
        self.assertEqual(lookup["nationality"], "german")
        self.assertEqual(lookup["kind"], "security_unit")


class StrategicSemanticEventTests(unittest.TestCase):
    def test_air_attack_and_recon_emit_theater_asset_events(self):
        attack = D["semantic_events"](
            {
                "action_type": "air_attack",
                "action_record": {"dfe_id": 17, "killed": 1, "suppressed": 2, "stragglers": 0, "destr": False},
                "changed_units": [{"id": 17, "name": "enemy"}],
            }
        )[0]
        self.assertEqual(attack["type"], "theater_asset")
        self.assertEqual(attack["target_id"], 17)
        self.assertEqual(attack["outcome"]["killed"], 1)
        self.assertIn("Air attack struck enemy unit 17", attack["summary"])
        recon = D["semantic_events"](
            {"action_type": "long_range_recon", "action_record": {"uv": [151, 286]}}
        )[0]
        self.assertEqual(recon["type"], "theater_asset")
        self.assertEqual(recon["uv"], [151, 286])

    def test_card_action_aliases_are_classified_as_card_events(self):
        sabotage = D["semantic_events"](
            {"action_type": "sabotage", "action_record": {"position": 4, "uv": [161, 291]}}
        )[0]
        self.assertEqual(sabotage["type"], "card_action")
        self.assertEqual(sabotage["details"]["position"], 4)
        elite = D["semantic_events"](
            {"action_type": "elite_store", "action_record": {"position": 5}}
        )[0]
        self.assertEqual(elite["type"], "card_action")


class NativeAnimationReplayTests(unittest.TestCase):
    def test_status_reports_native_animation_without_treating_turn_as_handoff(self):
        game = types.SimpleNamespace(ar_ord=3)

        class Proxy:
            def __init__(self):
                self._game = game
                self.turn_seq = ("axis", "allies")
                self.view_faction = "axis"
                self.phasing_faction = "axis"
                self.turn = 1
                self.phase = 0
                self.num_turns = 11
                self.hotseat = True

            def is_game_finished(self):
                return False

            def is_in_deployment_phase(self):
                return False

            def is_viewer_phasing(self):
                return self.phase == 1 or self.turn == 1

        proxy = Proxy()
        ctrl = types.SimpleNamespace(state="active.phasing.animation", game_proxy=proxy)
        app = types.SimpleNamespace(ctrl=types.SimpleNamespace(world_ctrl=ctrl), sys=types.SimpleNamespace())
        D["_VIEW_CACHE"][(id(game), "axis")] = proxy
        playing = D["get_status"](app, "axis")
        self.assertEqual(playing["phase"], "agent_animating")
        self.assertTrue(playing["animating"])
        self.assertFalse(playing["can_act"])
        ctrl.state = "active.phasing"
        idle = D["get_status"](app, "axis")
        self.assertEqual(idle["phase"], "agent_turn")
        self.assertTrue(idle["animating"] is False)
        self.assertTrue(idle["can_act"])
        self.assertEqual(idle["revision"], "1:0:3")

    def test_generic_action_uses_native_observer_animation_and_switches_state(self):
        calls = []
        ctrl = types.SimpleNamespace()
        ctrl.game_proxy = object()
        ctrl._play_action_animation = lambda ar, changes, proxy: (calls.append(("animate", ar, changes, proxy)) or (1250, "callback-sentinel"))
        ctrl._switch_state = lambda state, **kwargs: calls.append(("switch", state, kwargs))
        record = types.SimpleNamespace(ar_type="naval_assault")
        changes = types.SimpleNamespace(events={})
        result = D["_start_native_action_animation"](ctrl, record, changes, {"card_position": None}, enabled=True)
        self.assertEqual(result["played"], True)
        self.assertEqual(result["native_animation"], "naval_assault")
        self.assertEqual(result["wait_ms"], 1250)
        self.assertEqual(calls[0], ("animate", record, changes, ctrl.game_proxy))
        self.assertEqual(calls[1], ("switch", ".animation", {"wait": 1250, "anm_callback": "callback-sentinel"}))

    def test_tactical_card_animation_passes_card_position(self):
        calls = []

        def play_tactical(ar, changes, *, card_position):
            calls.append((ar, changes, card_position))
            return 900

        ctrl = types.SimpleNamespace()
        ctrl.view = types.SimpleNamespace(play_tactical_para_drop_anm=play_tactical)
        ctrl._play_action_animation = lambda *a: calls.append("wrong-path") or (0, None)
        ctrl._switch_state = lambda *a, **k: calls.append("wrong-switch")
        record = types.SimpleNamespace(ar_type="tactical_para_drop")
        changes = types.SimpleNamespace()
        result = D["_start_native_action_animation"](ctrl, record, changes, {"card_position": 7}, enabled=True)
        self.assertTrue(result["played"])
        self.assertEqual(result["duration_ms"], 900)
        self.assertEqual(calls, [(record, changes, 7)])

    def test_animation_failures_are_reported_and_never_raise(self):
        ctrl = types.SimpleNamespace()
        ctrl.game_proxy = object()
        ctrl._play_action_animation = lambda *a: (0, None)
        ctrl._switch_state = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("no such state"))
        result = D["_start_native_action_animation"](
            ctrl, types.SimpleNamespace(ar_type="move"), types.SimpleNamespace(), None, enabled=True
        )
        self.assertFalse(result["played"])
        self.assertIn("no such state", result["error"])
        missing = D["_start_native_action_animation"](types.SimpleNamespace(), types.SimpleNamespace(ar_type="move"), object(), None, enabled=True)
        self.assertFalse(missing["played"])
        self.assertTrue(D["_NATIVE_ANIMATION_REPLAY_ENABLED"])
        disabled = D["_start_native_action_animation"](ctrl, types.SimpleNamespace(ar_type="combat"), object(), None, enabled=False)
        self.assertFalse(disabled["played"])
        self.assertIn("quarantined", disabled["reason"])


class EnrouteDeploymentTests(unittest.TestCase):
    class View(AssetView):
        view_faction = "allies"

        def enroute_hqs_all_turns(self, is_phasing):
            hqs = [
                types.SimpleNamespace(delay=1, hq=types.SimpleNamespace(id=21, faction="allies", name_brief="First Army", template="us_hq", general="Bradley"), allow=True),
                types.SimpleNamespace(delay=2, hq=types.SimpleNamespace(id=22, faction="allies", name_brief="Second Army", template="uk_hq", general="Dempsey"), allow=False),
                types.SimpleNamespace(delay=1, hq=types.SimpleNamespace(id=77, faction="axis", name_brief="Enemy HQ", template="ger_hq", general="Rommel"), allow=True),
            ]
            return types.SimpleNamespace(iter_data=lambda: iter(hqs))

        def enroute_hq_positions(self, hq_id):
            if int(hq_id) == 21:
                return {(13, 14), (11, 12), (11, 12)}
            if int(hq_id) == 77:
                return {(0, 0)}
            raise AssertionError("positions must not be queried when not deployable")

        def enroute_units_all_turns(self, is_phasing):
            units = [
                types.SimpleNamespace(delay=1, unit=types.SimpleNamespace(id=146, faction="allies", name_brief="Reinforcement", type="us_inf_42", template=None, act_st=4, max_st=4), allow=True),
            ]
            return types.SimpleNamespace(iter_data=lambda: iter(units))

        def enroute_unit_positions(self, unit_id):
            return [(4, 5), (6, 7)]

    def test_enroute_inventory_separates_own_and_enemy_schedules(self):
        view = self.View()
        enroute = D["_enroute_inventory"](APP, view)
        self.assertEqual([entry["id"] for entry in enroute["hqs"]], [21, 22])
        self.assertEqual([entry["id"] for entry in enroute["enemy_hqs"]], [77])
        self.assertNotIn("positions", enroute["enemy_hqs"][0])
        first, second = enroute["hqs"]
        self.assertEqual(first["name"], "name:First Army")
        self.assertEqual(first["delay"], 1)
        self.assertTrue(first["deployable_now"])
        self.assertEqual(first["positions"], [[11, 12], [13, 14]])
        self.assertEqual(first["general"], "name:Bradley")
        self.assertFalse(second["deployable_now"])
        self.assertEqual(second["positions"], [])
        self.assertEqual([(entry["id"], entry["positions"]) for entry in enroute["units"]], [(146, [[4, 5], [6, 7]])])

    def test_strategic_options_generate_only_deployable_enroute_actions(self):
        internal, unsupported, context = D["_special_internal_options"](APP, self.View())
        hqs = [item for item in internal if item["group"] == "enroute_hqs"]
        units = [item for item in internal if item["group"] == "enroute_units"]
        self.assertEqual(unsupported, [])
        self.assertEqual(
            [(item["public"]["kind"], item["public"]["hq_id"], item["public"]["to"]) for item in hqs],
            [("enroute_hq", 21, [11, 12]), ("enroute_hq", 21, [13, 14])],
        )
        self.assertTrue(all(item["fn_name"] == "action_enroute_hq" for item in hqs))
        self.assertEqual(hqs[0]["args"], (21, (11, 12)))
        self.assertEqual(
            [(item["public"]["kind"], item["public"]["unit_id"], item["public"]["to"]) for item in units],
            [("enroute_unit", 146, [4, 5]), ("enroute_unit", 146, [6, 7])],
        )
        self.assertTrue(all(item["fn_name"] == "action_enroute_unit" for item in units))
        self.assertEqual([entry["id"] for entry in context["enroute_hqs"]], [21, 22])
        groups = D["_group_special_options"](internal)
        self.assertEqual(len(groups["enroute_hqs"]), 2)
        self.assertEqual(len(groups["enroute_units"]), 2)
        self.assertEqual(
            D["_normalise_special_lookup"]("enroute_hq", {"kind": "enroute_hq", "hq_id": "21", "to": ["11", "12"]}),
            {"kind": "enroute_hq", "hq_id": 21, "to": [11, 12]},
        )
        self.assertIn("waiting headquarters 21", D["_special_explanation"]("enroute_hq", hqs[0]["public"]))

    def test_occupied_visible_candidates_are_filtered_before_enroute_listing(self):
        class OccupiedView(self.View):
            viewer_id = 0
            turn_seq = ("allies", "axis")

            def get_uv_owner(self, uv):
                return 0  # native owner is a phase index, not the faction string

            def is_uv_positionable(self, uv):
                return True

            def has_unit_at(self, uv):
                return tuple(uv) == (4, 5)

            def has_hq_at(self, uv):
                return tuple(uv) == (13, 14)

        view = OccupiedView()
        enroute = D["_enroute_inventory"](APP, view)
        hq = enroute["hqs"][0]
        unit = enroute["units"][0]
        self.assertEqual(hq["positions"], [[11, 12]])
        self.assertEqual(
            hq["filtered_out_positions"],
            [{"to": [13, 14], "reason": "occupied_by_hq"}],
        )
        self.assertTrue(hq["deployable_now"])
        self.assertEqual(unit["positions"], [[6, 7]])
        self.assertEqual(
            unit["filtered_out_positions"],
            [{"to": [4, 5], "reason": "occupied_by_unit"}],
        )
        self.assertTrue(unit["deployable_now"])

        internal, _unsupported, _context = D["_special_internal_options"](APP, view)
        self.assertEqual(
            [(item["public"]["kind"], item["public"]["to"]) for item in internal if item["group"] == "enroute_hqs"],
            [("enroute_hq", [11, 12])],
        )
        self.assertEqual(
            [(item["public"]["kind"], item["public"]["to"]) for item in internal if item["group"] == "enroute_units"],
            [("enroute_unit", [6, 7])],
        )

    def test_numeric_owner_and_unusable_single_candidate_are_screened(self):
        class UnusableView(self.View):
            viewer_id = 0
            turn_seq = ("allies", "axis")

            def get_uv_owner(self, uv):
                return 0 if tuple(uv) in {(4, 5), (6, 7)} else 1

            def is_uv_positionable(self, uv):
                return tuple(uv) != (6, 7)

            def has_hq_at(self, uv):
                return False

        enroute = D["_enroute_inventory"](APP, UnusableView())
        hq = enroute["hqs"][0]
        unit = enroute["units"][0]
        # HQ positions 11,12 and13,14 are owned by the opponent in this fake.
        self.assertEqual(hq["positions"], [])
        self.assertFalse(hq["deployable_now"])
        self.assertEqual(
            [item["reason"] for item in hq["filtered_out_positions"]],
            ["not_owned_by_seat", "not_owned_by_seat"],
        )
        # (4,5) is own and playable; (6,7) is own but not positionable.
        self.assertEqual(unit["positions"], [[4, 5]])
        self.assertEqual(
            unit["filtered_out_positions"],
            [{"to": [6, 7], "reason": "not_positionable"}],
        )
        self.assertTrue(unit["deployable_now"])


class ExtraInfoTests(unittest.TestCase):
    class View(AssetView):
        phase = 1
        turn = 2
        phasing_faction = "axis"
        prestige = 55
        num_turns = 9
        _game = types.SimpleNamespace(ar_ord=5, ar_list=[])

        def get_visible_supply_hubs(self):
            return [types.SimpleNamespace(id=3, uv=(4, 5), faction="axis")]

        def get_visible_supply_sources(self, phase):
            return [types.SimpleNamespace(id=4, uv=(5, 6), phase=phase)]

        def get_all_bridges(self):
            return types.SimpleNamespace(existing=[{"uvt": [4, 5, 1]}], destroyed=[])

        def get_functional_bridges_uvts(self):
            return [(4, 5, 1)]

        def get_airports_data(self):
            return types.SimpleNamespace(destroyed=[], created=[])

        def get_intel_markers(self, sort_by_next_unit=False):
            return [(7, 8)]

        def get_ct_supply_hubs_out_of_supply(self):
            return [9]

        def get_rivers_and_bridges(self):
            return {"rivers": list(range(180)), "bridges": [{"position": [1, 2], "state": "existing"}]}

        def get_available_trucks(self):
            return 3

        def get_available_trucks_list(self, phase):
            return [3, 2, 1, 0]

        def get_weather_data(self):
            return {(3, 4): "mud"}

        def get_movement_view_data(self):
            return {
                (3, 4): types.SimpleNamespace(zoc=True, min_3=False, is_empty=False),
                (5, 6): types.SimpleNamespace(zoc=False, min_3=True, is_empty=True),
            }

        def get_supply_value(self):
            return 72

        def get_supply_values(self, is_viewer):
            return {
                "hex_icons": {(3, 4): "rail" if not is_viewer else "depot"},
                "uvs": {(3, 4): (2, 1)},
                "uvs_selected": {},
                "out_of_supply": {(5, 6)},
                "out_of_supply_units": {(1, 1): 2},
                "out_of_supply_hqs": {},
                "supply_sources": [],
                "cities": [],
                "bridges": [],
                "possible_hub_positions": {(3, 4)},
                "impossible_hub_positions": set(),
            }

        def elite_store_deployable(self):
            return {"infantry": 2, "armor": 1}

        def elite_store_deployable_to_unit(self, unit_id):
            if int(unit_id) == 1:
                return types.SimpleNamespace(
                    iter_data=lambda: iter([types.SimpleNamespace(ident="steps", allow=True, spec=None, price=20)])
                )
            return None

        def get_pending_cards(self):
            return [types.SimpleNamespace(card_type="air_attack_axis", unit_id=None)]

        def get_card_type(self, card_type):
            return types.SimpleNamespace(title="id_card_air_attack", subtitle="id_card_sub")

        def hq_upgrades_pending(self):
            return {1}

        def get_hq(self, hq_id):
            return types.SimpleNamespace(id=1, name_brief="hq-one") if int(hq_id) == 1 else None

        def get_next_hq_upgrade(self, hq_id):
            return [types.SimpleNamespace(type="cp_upgrade", prestige_cost=30, enabled=True, max_cp=8)]

    def test_all_sections_read_only_pools_rewards_and_upgrade_candidates(self):
        info = D["_extra_info_from_view"](APP, self.View())
        self.assertTrue(info["read_only"])
        self.assertEqual(
            info["included"],
            ["map", "overlays", "logistics", "topbar", "rewards", "hq_upgrades", "history", "debrief"],
        )
        self.assertNotIn("errors", info)
        self.assertEqual(info["map"]["visible_supply_hubs"][0]["id"], 3)
        self.assertEqual(info["map"]["visible_supply_sources"][0]["phase"], 1)
        self.assertEqual(info["map"]["bridges"]["existing"][0]["uvt"], [4, 5, 1])
        self.assertEqual(info["map"]["intel_markers"], [[7, 8]])
        self.assertEqual(info["map"]["bridges_and_rivers"]["rivers"]["returned"], 180)
        self.assertTrue(info["map"]["bridges_and_rivers"]["rivers"]["truncated"])
        self.assertEqual(len(info["map"]["bridges_and_rivers"]["rivers"]["items"]), 160)
        self.assertEqual(info["logistics"]["available_trucks"], 3)
        self.assertEqual(info["logistics"]["trucks"], [3, 2, 1, 0])
        self.assertEqual(info["logistics"]["trucks_now_and_next_three_turns"], [3, 2, 1, 0])
        self.assertEqual(info["logistics"]["elite_store_deployable"], {"infantry": 2, "armor": 1})
        self.assertEqual(info["logistics"]["elite_store_eligible_unit_ids"], [1])
        self.assertEqual(info["logistics"]["elite_replacement_options"][0]["fp_identifier"], "steps")
        self.assertEqual(info["pending_cards"][0]["card_type"], "air_attack_axis")
        self.assertEqual(info["pending_cards"][0]["title"], "name:id_card_air_attack")
        self.assertEqual(info["hq_upgrades"][0]["hq_name"], "name:hq-one")
        self.assertEqual(info["hq_upgrades"][0]["options"][0]["type"], "cp_upgrade")
        self.assertNotIn("action", info["hq_upgrades"][0]["options"][0])
        self.assertEqual(
            info["overlays"]["weather"]["cells"],
            [{"uv": [3, 4], "weather": "mud"}],
        )
        movement = info["overlays"]["movement"]
        self.assertEqual(movement["zoc_uvs"], [[3, 4]])
        self.assertEqual(movement["min_3_uvs"], [[5, 6]])
        self.assertEqual(movement["known_empty_uvs"], [[5, 6]])
        own_supply = info["overlays"]["own_supply_view"]
        self.assertEqual(own_supply["hex_icons"], [{"uv": [3, 4], "value": "depot"}])
        self.assertEqual(own_supply["out_of_supply"], [[5, 6]])
        enemy_supply = info["overlays"]["enemy_supply_view"]
        self.assertEqual(enemy_supply["hex_icons"], [{"uv": [3, 4], "value": "rail"}])
        self.assertEqual(enemy_supply["uvs"], [{"uv": [3, 4], "value": [2, 1]}])
        self.assertEqual(info["topbar"]["theater_supply_percent"], 72)
        self.assertEqual(info["topbar"]["trucks_now_and_next_three_turns"], [3, 2, 1, 0])
        self.assertEqual(info["topbar"]["prestige"], 55)
        self.assertEqual(info["topbar"]["turn_limit"], 9)
        self.assertEqual(info["history"]["source"], "current_ar_list")
        self.assertEqual(info["history"]["records"], [])

    def test_sections_can_be_selected_and_invalid_names_rejected(self):
        only = D["_extra_info_from_view"](APP, self.View(), ["logistics"])
        self.assertEqual(set(only), {"revision", "turn", "active_faction", "included", "read_only", "logistics"})
        with self.assertRaises(D["DomainError"]) as caught:
            D["_extra_info_from_view"](APP, self.View(), ["teleport"])
        self.assertEqual(caught.exception.code, "invalid_argument")

    def test_no_native_elite_store_is_reported_as_unavailable_not_error(self):
        class NoEliteStoreView(self.View):
            def elite_store_deployable(self):
                raise AttributeError("'NoneType' object has no attribute 'deploy_store'")

        info = D["_extra_info_from_view"](APP, NoEliteStoreView(), ["logistics"])
        logistics = info["logistics"]
        self.assertIsNone(logistics["elite_store_deployable"])
        self.assertFalse(logistics["elite_store_available"])
        self.assertIn("No elite replacement store", logistics["elite_store_note"])
        self.assertNotIn("errors", info)


class StrikeForecastTests(unittest.TestCase):
    class View(AssetView):
        def get_theater_assets(self):
            assets = super().get_theater_assets()
            for asset in assets:
                if asset.asset == "saturation_strike":
                    asset.remaining_uses_turn = 1
            return assets

        def get_air_attack_shift(self, attack_type, uv):
            self.calls.append((attack_type, tuple(uv)))
            return types.SimpleNamespace(
                att_total=20, dfe_total=10, att_killed=0, att_suppressed=0,
                dfe_killed=1, dfe_suppressed=2, retreat_prob=0.5, overrun_prob=0.0,
                destr_prob=0.0, att_stragglers=0, dfe_stragglers=1,
                attacker=types.SimpleNamespace(id=95), defender=types.SimpleNamespace(id=2),
            )

        def get_saturation_danger_uvs(self, uv):
            return [(6, 7)]

    def setUp(self):
        self.view = self.View()
        self.view.calls = []

    def test_air_strike_forecast_is_attached_to_live_options(self):
        internal, _unsupported, _context = D["_special_internal_options"](APP, self.view)
        option = next(item["public"] for item in internal if item["public"].get("kind") == "air_attack")
        self.assertEqual(option["target_id"], 2)
        self.assertIn("game_forecast", option)
        self.assertIn("native_odds", option)
        self.assertEqual(option["native_odds"]["att_total"], 20)
        self.assertIn(["air_attack", [6, 6]], [[kind, list(uv)] for kind, uv in self.view.calls])

    def test_saturation_reports_danger_hexes_and_naval_uses_dedicated_shift(self):
        view = self.view
        view.get_naval_bombardment_shift = lambda uv: types.SimpleNamespace(att_total=9) if tuple(uv) == (6, 6) else None
        internal, _u, _c = D["_special_internal_options"](APP, view)
        sat = next(item["public"] for item in internal if item["public"].get("kind") == "saturation_strike")
        self.assertEqual(sat["danger_uvs"], [[6, 7]])
        self.assertIn("native_odds", sat)


class RemainingCommandsTests(unittest.TestCase):
    class View(CardView):
        def get_available_trucks(self):
            return 2

        def get_available_trucks_list(self, phase):
            return ["opel", "opel", "opel"]

        def possible_supply_hub_positions(self):
            return [(20, 30), (21, 31)]

        def get_visible_supply_hubs(self):
            return [
                types.SimpleNamespace(uv=(3, 3), trucks=2),
                types.SimpleNamespace(uv=(9, 9), trucks=1),
            ]

        def get_uv_owner(self, uv):
            return "axis" if tuple(uv) == (3, 3) else "allies"

        def elite_store_deployable_to_unit(self, unit_id):
            if int(unit_id) == 1:
                return types.SimpleNamespace(
                    iter_data=lambda: iter(
                        [
                            types.SimpleNamespace(ident="steps", allow=True, price=20, spec=None),
                            types.SimpleNamespace(ident="blocked", allow=False, price=99, spec=None),
                        ]
                    )
                )
            return None

        def get_pending_cards(self):
            return [
                types.SimpleNamespace(card_type="air_attack_axis", unit_id=None),
                types.SimpleNamespace(card_type="tactical_para_german", unit_id=146),
            ]

        def get_card_type(self, card_type):
            return types.SimpleNamespace(title="title:" + card_type)

        def hq_upgrades_pending(self):
            return {1}

        def get_hq(self, hq_id):
            return types.SimpleNamespace(id=1, name_brief="hq-one") if int(hq_id) == 1 else None

        def get_next_hq_upgrade(self, hq_id):
            return [
                types.SimpleNamespace(type="cp_upgrade", enabled=True, prestige_cost=30, max_cp=8),
                types.SimpleNamespace(type="paid_specialization", enabled=False, prestige_cost=50, action="operations"),
            ]

    def setUp(self):
        self.view = self.View()
        self.internal, self.unsupported, self.context = D["_special_internal_options"](APP, self.view)

    def public(self, group):
        return [item["public"] for item in self.internal if item["group"] == group]

    def test_truck_and_elite_options_follow_native_candidates(self):
        self.assertEqual(self.unsupported, [])
        logistics = self.public("logistics")
        self.assertIn({"kind": "deploy_truck", "to": [20, 30], "trucks_available": 2}, logistics)
        self.assertIn({"kind": "deploy_truck", "to": [21, 31], "trucks_available": 2}, logistics)
        reorg = [o for o in logistics if o["kind"] == "reorg_truck"]
        self.assertEqual(reorg, [{"kind": "reorg_truck", "to": [3, 3], "hub_trucks": 2}])
        elite = [o for o in logistics if o["kind"] == "elite_store_deploy_to_unit"]
        self.assertEqual(len(elite), 1)
        self.assertEqual((elite[0]["unit_id"], elite[0]["fp_identifier"]), (1, "steps"))
        self.assertEqual(self.context["logistics"]["available_trucks"], 2)
        self.assertEqual(len(self.context["logistics"]["elite_replacements"]), 1)
        self.assertEqual(self.view.get_pending_cards()[0].card_type, "air_attack_axis")

    def test_pending_cards_only_go_to_empty_hand_slots(self):
        pending = self.public("pending_cards")
        self.assertEqual(len(pending), 4)  # two pending cards x two empty slots (11, 12)
        slots = {item["position"] for item in pending}
        self.assertEqual(slots, {11, 12})
        self.assertIn(
            {"kind": "add_pending_card", "position": 11, "card_type": "tactical_para_german", "unit_id": 146, "title": "name:title:tactical_para_german"},
            pending,
        )
        self.assertIn(
            {"kind": "add_pending_card", "position": 12, "card_type": "air_attack_axis", "unit_id": None, "title": "name:title:air_attack_axis"},
            pending,
        )
        self.assertEqual(len(self.context["pending_cards"]), 2)

    def test_only_enabled_hq_upgrades_are_offered(self):
        upgrades = self.public("hq_upgrades")
        self.assertEqual(len(upgrades), 1)
        option = upgrades[0]
        self.assertEqual((option["hq_id"], option["hq_name"], option["upgrade"]), (1, "name:hq-one", "cp_upgrade"))
        self.assertEqual(option["prestige_cost"], 30)
        self.assertEqual(option["max_cp"], 8)

    def test_new_commands_match_and_dispatch_with_native_arguments(self):
        truck = D["_special_match"](APP, self.view, {"kind": "deploy_truck", "to": [20, 30]})
        self.assertEqual((truck["fn_name"], truck["args"]), ("action_deploy_truck", ((20, 30),)))
        reorg = D["_special_match"](APP, self.view, {"kind": "reorg_truck", "to": [3, 3]})
        self.assertEqual((reorg["fn_name"], reorg["args"]), ("action_reorg_truck", ((3, 3),)))
        elite = D["_special_match"](APP, self.view, {"kind": "elite_store_deploy_to_unit", "unit_id": 1, "fp_identifier": "steps"})
        self.assertEqual((elite["fn_name"], elite["args"]), ("action_elite_store_deploy_to_unit", (1, "steps")))
        upgrade = D["_special_match"](APP, self.view, {"kind": "hq_upgrade", "hq_id": 1, "upgrade": "cp_upgrade"})
        self.assertEqual((upgrade["fn_name"], upgrade["args"]), ("action_hq_upgrade", (1, "cp_upgrade")))
        pending = D["_special_match"](APP, self.view, {"kind": "add_pending_card", "position": 11, "card_type": "air_attack_axis", "unit_id": None})
        self.assertEqual((pending["fn_name"], pending["args"]), ("action_add_pending_card", (11, "air_attack_axis", None)))
        with self.assertRaises(D["DomainError"]):
            D["_special_match"](APP, self.view, {"kind": "hq_upgrade", "hq_id": 1, "upgrade": "paid_specialization"})

    def test_supply_namespace_and_numeric_ownership_populate_network_and_options(self):
        class NativeView(self.View):
            viewer_id = 0
            phase = 0

            def get_uv_owner(self, uv):
                return 0 if tuple(uv) == (3, 3) else 1

            def get_available_trucks(self):
                return 2

            def get_available_trucks_list(self, phase):
                return [2, 0, 0, 0]

            def possible_supply_hub_positions(self):
                return types.SimpleNamespace(
                    traffic={(20, 30), (21, 31)},
                    hubs={(3, 3)},
                    stragglers={(99, 99)},
                )

        view = NativeView()
        snapshot = D["_supply_network_snapshot"](view)
        self.assertEqual(snapshot["available_trucks"], 2)
        self.assertEqual(snapshot["owned_hubs"], [{"uv": [3, 3], "trucks": 2}])
        self.assertEqual(snapshot["possible_new_hub_positions"], [[20, 30], [21, 31]])
        self.assertEqual(snapshot["reinforceable_hub_positions"], [[3, 3]])
        self.assertNotIn("position_probe_error", snapshot)
        internal, _unsupported, context = D["_special_internal_options"](APP, view)
        logistics = [item["public"] for item in internal if item["group"] == "logistics"]
        self.assertEqual(
            sorted(tuple(item["to"]) for item in logistics if item["kind"] == "deploy_truck"),
            [(20, 30), (21, 31)],
        )
        self.assertEqual(
            [tuple(item["to"]) for item in logistics if item["kind"] == "reorg_truck"],
            [(3, 3)],
        )
        self.assertEqual(context["logistics"]["available_trucks"], 2)


if __name__ == "__main__":
    unittest.main()
