"""Regression coverage for native HQ bridge positions versus valid uvt payloads."""

from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
TESTS_DIR = Path(__file__).resolve().parent
if str(TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR))

import test_turn_awareness as T  # noqa: E402


D = T.D
APP = T.APP


class FakeHexMap:
    def __init__(self, mapping):
        self.mapping = mapping

    def coordinate_to_uvt(self, coordinate):
        return self.mapping[tuple(float(value) for value in coordinate)]


class FakeBridgeHQView:
    view_faction = "allies"
    turn = 2
    phase = 0

    def __init__(self):
        self._game = types.SimpleNamespace(ar_ord=95)
        self.hq = types.SimpleNamespace(
            id=22,
            faction="allies",
            branches={
                "bridges": [
                    types.SimpleNamespace(action=kind, cost=2, sp_avail=1)
                    for kind in ("bridge_repair", "bridge_destroy", "bridge_create")
                ]
            },
        )
        # Real HQState returns (bridge.position, river_type).  These positions
        # are native world coordinates; the second number is NOT a direction.
        self.positions = {
            "bridge_repair": [
                ((56.75720384399414, 54.89258178588867), 1),
                ((58.223529688232425, 52.61495954101562), 2),
            ],
            "bridge_destroy": [((29.0, 29.0), 1)],
            # GameData-style and direct uvt triples are accepted as well.
            "bridge_create": [((26, 29, 2), 2), ((24, 25, 0), 1)],
        }
        self.hexmap = FakeHexMap({
            (56.75720384399414, 54.89258178588867): (37, 31, 1),
            (58.223529688232425, 52.61495954101562): (38, 30, 1),
            (29.0, 29.0): (29, 29, 1),
        })
        self.vector_map = types.SimpleNamespace(hexmap=self.hexmap)

    def get_hq(self, hq_id):
        return self.hq if int(hq_id) == int(self.hq.id) else None

    def hq_enough_cp_for_action(self, hq_id, action):
        return True

    def hq_bridge_repair_positions(self, hq_id):
        return self.positions["bridge_repair"]

    def hq_bridge_destroy_positions(self, hq_id):
        return self.positions["bridge_destroy"]

    def hq_bridge_create_positions(self, hq_id):
        return self.positions["bridge_create"]


class BridgeUvtRegressionTests(unittest.TestCase):
    def test_reported_repair_option_converts_world_pair_to_integer_uvt(self):
        view = FakeBridgeHQView()
        raw = ((56.75720384399414, 54.89258178588867), 1)
        self.assertEqual(D["_native_bridge_uvt"](view, raw), (37, 31, 1))
        # The old malformed value is not accepted as already-normalized uvt.
        self.assertIsNone(D["_normalise_native_uvt"](raw))
        self.assertIsNone(D["_normalise_native_uvt"]((37, 31)))
        self.assertIsNone(D["_normalise_native_uvt"]((37, 31, 3)))
        self.assertIsNone(D["_normalise_native_uvt"]((37.5, 31, 1)))
        self.assertEqual(D["_normalise_native_uvt"]((37, 31, 1)), (37, 31, 1))
        self.assertEqual(D["_normalise_native_uvt"]([37, 31, 2]), (37, 31, 2))

    def test_all_bridge_option_kinds_emit_valid_triples_and_matching_args(self):
        view = FakeBridgeHQView()
        internal, unsupported = D["_hq_internal_options"](view, 22)
        expected = {
            "bridge_repair": [[37, 31, 1], [38, 30, 1]],
            "bridge_destroy": [[29, 29, 1]],
            "bridge_create": [[26, 29, 2], [24, 25, 0]],
        }
        self.assertEqual(unsupported, [])
        by_kind = {}
        for item in internal:
            public = item["public"]
            by_kind.setdefault(public["kind"], []).append(public)
            uvt = item["args"][1]
            # This is the exact native uvt_schema shape: three exact,
            # nonnegative Python ints, direction in (0,1,2).
            self.assertIs(type(uvt), tuple)
            self.assertEqual(len(uvt), 3)
            self.assertTrue(all(type(part) is int for part in uvt))
            self.assertIn(uvt[2], (0, 1, 2))
            self.assertEqual(public["uvt"], list(uvt))
        self.assertEqual(
            {kind: [item["uvt"] for item in items] for kind, items in by_kind.items()},
            expected,
        )
        # The nested coordinate/river-type pair must never survive as uvt.
        serialized = str(internal)
        self.assertNotIn("56.757", serialized)

    def test_hq_match_and_canonical_lookup_bind_valid_uvt_not_float_pair(self):
        view = FakeBridgeHQView()
        item = D["_hq_match"](
            APP, view, {"kind": "bridge_repair", "hq_id": 22, "uvt": [37, 31, 1]}
        )
        self.assertEqual(item["public"]["uvt"], [37, 31, 1])
        self.assertEqual(item["args"], (22, (37, 31, 1)))
        canonical = D["_normalise_hq_lookup"](
            "bridge_repair", {"kind": "bridge_repair", "hq_id": 22, "uvt": [37, 31, 1]}
        )
        self.assertEqual(canonical["uvt"], [37, 31, 1])
        with self.assertRaises(D["DomainError"]) as caught:
            D["_normalise_hq_lookup"](
                "bridge_repair",
                {
                    "kind": "bridge_repair",
                    "hq_id": 22,
                    "uvt": [[56.75720384399414, 54.89258178588867], 1],
                },
            )
        self.assertEqual(caught.exception.code, "invalid_argument")
        self.assertIn("three nonnegative integers", caught.exception.message)


if __name__ == "__main__":
    unittest.main()
