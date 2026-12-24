"""Regression coverage for sparse native terrain being mistaken for the map."""

from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
TESTS_DIR = Path(__file__).resolve().parent
if str(TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR))

import test_turn_awareness as T  # noqa: E402


D = T.D
APP = T.APP


class SparseTerrainBackend:
    """Model VectorMap's complete allocation plus Game's sparse feature filter."""

    CODES = {
        (1, 1): "CLR",
        (2, 1): "FOR",
        (3, 1): "CTY",
        (4, 1): "SEA",
        (1, 2): "HIL",
        (2, 2): "CLR",
        (3, 2): "CLR",
        (4, 2): "SWP",
    }

    def __init__(self):
        self.filtered: set[str] = set()

    def get_terrain(self):
        # The real implementation is a numpy array; _get_terrain_data iterates
        # it.  A plain row table preserves the same shape for this read helper.
        return [["CLR", "FOR", "CTY", "SEA"], ["HIL", "CLR", "CLR", "SWP"]]

    def _get_terrain_data(self, terrain, no_types_method, uvs=None):
        result = {}
        for uv, code in self.CODES.items():
            if no_types_method(code):
                self.filtered.add(code)
                continue
            result[uv] = types.SimpleNamespace(terrain_name=code, fort=None)
        return result


class SparseNativeTerrainView(T.InfoParitySituationView):
    """A map whose native get_terrain_data lacks default/sea tiles."""

    def __init__(self):
        super().__init__()
        self.backend = SparseTerrainBackend()
        self.vector_map = self.backend
        # Native Game.get_terrain_data returns non-CLR/non-sea tiles, fort
        # placeholders with terrain_name=None, weather-adjusted names and
        # fortifications.  It omits CLR tiles even when a unit/objective is
        # there.  This exactly reproduces the live Overlord response shape.
        self.terrain = {
            (2, 1): types.SimpleNamespace(terrain_name="FOR", fort=None),
            (3, 1): types.SimpleNamespace(terrain_name="CTY", fort=2),
            (1, 2): types.SimpleNamespace(terrain_name="HIL", fort=None),
            (2, 2): types.SimpleNamespace(terrain_name=None, fort=1),
            (4, 2): types.SimpleNamespace(terrain_name="SWP", fort=None),
        }
        # Native visible-FOW predicate returns True for obscured tiles.
        self.get_viewer_fow_method = lambda: (lambda _uv: False)


class SparseTerrainRegressionTests(unittest.TestCase):
    def test_complete_terrain_fills_default_and_sea_tiles_without_losing_forts(self):
        view = SparseNativeTerrainView()
        terrain = D["_full_terrain_data"](view)
        self.assertEqual(set(terrain), set(SparseTerrainBackend.CODES))
        self.assertEqual(view.backend.filtered, set())  # predicate kept every type
        names = {uv: tile.terrain_name for uv, tile in terrain.items()}
        self.assertEqual(names[(1, 1)], "CLR")
        self.assertEqual(names[(3, 2)], "CLR")
        self.assertEqual(names[(4, 1)], "SEA")
        # Enriched native entries survive, while a fort-only placeholder on
        # clear terrain receives its real name without mutating the original.
        self.assertEqual(terrain[(3, 1)].fort, 2)
        self.assertEqual((terrain[(2, 2)].terrain_name, terrain[(2, 2)].fort), ("CLR", 1))
        self.assertIsNone(view.terrain[(2, 2)].terrain_name)

    def test_probe_failure_keeps_real_sparse_data_and_does_not_invent_tiles(self):
        view = SparseNativeTerrainView()

        class BrokenBackend:
            def get_terrain(self):
                raise RuntimeError("native array unavailable")

        view.vector_map = BrokenBackend()
        terrain = D["_full_terrain_data"](view)
        self.assertEqual(set(terrain), set(view.terrain))
        self.assertIs(terrain[(2, 1)], view.terrain[(2, 1)])

    def test_situation_has_tiles_friendly_unit_and_visibility_at_reported_shape(self):
        view = SparseNativeTerrainView()
        result = D["_situation_from_view"](APP, view)
        self.assertEqual(result["scope"]["bbox"], [1, 1, 4, 2])
        self.assertEqual(result["scope"]["hexes"], 8)
        rows = {row["v"]: row for row in result["map_layers"]}
        self.assertEqual(rows[1]["terrain"], ".T#~")
        self.assertEqual(rows[1]["forces"], "F.E.")
        self.assertEqual(rows[1]["visibility"], "VVVV")
        self.assertEqual(rows[2]["terrain"], "^..%")
        self.assertEqual(rows[2]["forces"], "F.*E")
        self.assertEqual(rows[2]["visibility"], "VVVV")
        self.assertEqual(rows[1]["forts"], "..2.")
        self.assertEqual(rows[2]["forts"], ".1..")
        notable = {tuple(entry["uv"]): entry for entry in result["notable_hexes"]}
        self.assertEqual(notable[(1, 1)]["terrain"], "CLR")
        self.assertEqual(notable[(1, 1)]["friendly_units"][0]["id"], 1)
        self.assertEqual(notable[(1, 1)]["visibility"], "V")
        self.assertEqual(notable[(3, 2)]["terrain"], "CLR")
        self.assertEqual(notable[(3, 2)]["objectives"][0]["id"], 32)
        self.assertEqual(notable[(3, 2)]["visibility"], "V")
        # The fake has no bridge export endpoint; these native probes are
        # unavailable, but every populated terrain tile must remain readable.
        self.assertEqual(len(result["map_layers"]), 2)

    def test_get_map_returns_all_tiles_not_only_feature_tiles(self):
        view = SparseNativeTerrainView()
        with patch.dict(
            D,
            {"_require_agent_turn": lambda app, seat, allow_finished=True: (object(), view)},
        ):
            result = D["get_map"](APP, "allies", [1, 1, 4, 2])
        self.assertEqual(result["tile_count"], 8)
        tiles = {tuple(tile["uv"]): tile for tile in result["tiles"]}
        self.assertEqual(set(tiles), set(SparseTerrainBackend.CODES))
        self.assertEqual(tiles[(1, 1)]["terrain"], "CLR")
        self.assertEqual(tiles[(3, 2)]["terrain"], "CLR")
        self.assertEqual(tiles[(4, 1)]["terrain"], "SEA")

    def test_transport_probe_visits_restored_clear_tiles(self):
        view = SparseNativeTerrainView()
        calls = []

        def is_road_between(uvt):
            calls.append(tuple(int(value) for value in uvt))
            return tuple(int(value) for value in uvt) == (1, 1, 0)

        view.vector_map.is_road_between = is_road_between
        result = D["_collect_transport"](view)
        self.assertIn((1, 1, 0), calls)  # present only after full terrain fill
        self.assertTrue(result["available"]["roads"])
        self.assertIn(
            {"from": [1, 1], "to": None, "direction": 0, "uvt": [1, 1, 0]},
            result["roads"],
        )

    def test_long_range_recon_candidates_include_restored_clear_tiles(self):
        view = SparseNativeTerrainView()
        view.get_theater_assets = lambda: [
            types.SimpleNamespace(
                asset="long_range_recon",
                remaining_uses_turn=1,
                remaining_uses_total=1,
                uses_per_turn=1,
            )
        ]
        tested = []

        def is_long_range_recon_position(uv):
            tested.append(tuple(uv))
            return tuple(uv) in {(1, 1), (3, 2)}

        view.is_long_range_recon_position = is_long_range_recon_position
        internal, unsupported, _context = D["_special_internal_options"](APP, view)
        recon = [
            item["public"]
            for item in internal
            if item["group"] == "theater_assets"
            and item["public"].get("kind") == "long_range_recon"
        ]
        self.assertEqual([item["to"] for item in recon], [[1, 1], [3, 2]])
        self.assertIn((1, 1), tested)
        self.assertIn((3, 2), tested)
        self.assertNotIn("long_range_recon", unsupported)


if __name__ == "__main__":
    unittest.main()
