"""Regression coverage for the missing final Axis half-turn in post-game history."""

from __future__ import annotations

import importlib.util
import sys
import types
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
DOMAIN_PATH = ROOT / "bridge" / "domain.py"


def load_domain():
    spec = importlib.util.spec_from_file_location("_uoc2_mcp_v055_domain_test", DOMAIN_PATH)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module.__dict__


D = load_domain()


class HistoryView:
    view_faction = "allies"
    turn = 11
    phase = 1

    def __init__(self, game, *, finished=True):
        self._game = game
        self.finished = finished

    def is_game_finished(self):
        return self.finished


def app_for(history_factory):
    return types.SimpleNamespace(
        ctrl=types.SimpleNamespace(
            world_ctrl=types.SimpleNamespace(
                game_proxy=types.SimpleNamespace(get_history_proxy=history_factory)
            )
        )
    )


def page(turn, phase, actor, records):
    return {"turn": turn, "phase": phase, "actor": actor, "records": records}


class ArchiveBackedTerminalHistory:
    """Small model of native HistoryProxy around EndTurn.apply().

    The live game.ar_list is emptied after it has been archived.  A fresh
    HistoryProxy copies that empty terminal list.  Rewinding and reopening the
    terminal page through _set_on_turn() reads the archived actions instead.
    """

    def __init__(self, pages, terminal_index):
        self.pages = pages
        self.terminal_index = terminal_index
        self.index = terminal_index
        self.set_on_turn_calls = []
        self._current_turn = pages[terminal_index]["turn"]
        self._current_phase = pages[terminal_index]["phase"]
        self.phasing_faction = pages[terminal_index]["actor"]
        self._ar_list = []

    def _load(self, index):
        self.index = index
        loaded = self.pages[index]
        self._current_turn = loaded["turn"]
        self._current_phase = loaded["phase"]
        self.phasing_faction = loaded["actor"]
        self._ar_list = loaded["records"]

    def _set_on_turn(self, turn, phase):
        self.set_on_turn_calls.append((turn, phase))
        index = next(
            i
            for i, candidate in enumerate(self.pages)
            if candidate["turn"] == turn and candidate["phase"] == phase
        )
        self._load(index)

    def has_prev_turn(self):
        return self.index > 0

    def set_prev_turn(self):
        self._load(self.index - 1)


class FinishedHistoryArchiveTests(unittest.TestCase):
    def test_empty_terminal_proxy_page_is_reloaded_from_native_end_turn_archive(self):
        # The earlier phases are already available through normal backwards
        # navigation.  Only the terminal Axis page sits behind the emptied live
        # list.  Its ordinals deliberately follow the reported incident shape.
        archive_terminal = [
            types.SimpleNamespace(
                ar_ord=ordinal,
                ar_type="combat" if ordinal % 3 == 1 else "move",
                att_id=218 if ordinal % 3 == 1 else None,
                unit_id=218,
                route=[[25, 28], [24, 28]],
                dfe_id=213 if ordinal % 3 == 1 else None,
                location=[26, 28] if ordinal % 3 == 1 else None,
                retreat_route=None,
                straggler_moves=[],
            )
            for ordinal in range(734, 773)
        ]
        pages = [
            page(
                10,
                0,
                "allies",
                [types.SimpleNamespace(ar_ord=727, ar_type="move", unit_id=101, route=[[1, 2]])],
            ),
            page(
                11,
                0,
                "allies",
                [
                    types.SimpleNamespace(
                        ar_ord=731, ar_type="combat", att_id=264, dfe_id=228, location=[25, 27]
                    )
                ],
            ),
            page(11, 1, "axis", archive_terminal),
        ]
        game = types.SimpleNamespace(ar_list=[])
        fake = ArchiveBackedTerminalHistory(pages, terminal_index=2)
        self.assertEqual(fake._ar_list, [])

        result = D["_history_from_view"](app_for(lambda: fake), HistoryView(game), limit=50)

        self.assertEqual(fake.set_on_turn_calls, [(11, 1)])
        self.assertEqual(result["source"], "native_history_proxy")
        self.assertEqual(result["mode"], "postgame_full_replay")
        self.assertTrue(result["fog_redacted"] is False)
        self.assertTrue(result["complete"])
        self.assertTrue(result["terminal_snapshot_reloaded_from_archive"])
        self.assertEqual(result["returned"], 41)
        self.assertEqual(result["total_records"], 41)
        self.assertEqual(
            [row["ordinal"] for row in result["records"]],
            [727, 731, *range(734, 773)],
        )
        self.assertEqual(result["records"][-1]["ordinal"], 772)
        self.assertEqual(result["actor_counts"], {"allies": 2, "axis": 39})
        self.assertEqual(result["action_type_counts"]["combat"], 1 + 13)
        self.assertEqual(result["action_type_counts"]["move"], 27)
        self.assertEqual(result["turn_range"], {"first": 10, "last": 11})
        self.assertEqual(
            [(group["turn"], group["phase"], group["actor_faction"], group["record_count"])
             for group in result["groups"]],
            [(10, 0, "allies", 1), (11, 0, "allies", 1), (11, 1, "axis", 39)],
        )
        self.assertTrue(all(row["visibility"] == "postgame_full" for row in result["records"]))
        late_combat = next(row for row in result["records"] if row["ordinal"] == 736)
        self.assertEqual(late_combat["actor_faction"], "axis")
        self.assertEqual(late_combat["record"]["att_id"], 218)
        self.assertEqual(late_combat["record"]["dfe_id"], 213)
        # The reload only touches the native HistoryProxy, never the game.
        self.assertEqual(game.ar_list, [])

    def test_finished_midturn_page_with_live_records_is_not_replaced_by_stale_archive(self):
        live_record = types.SimpleNamespace(ar_ord=50, ar_type="move", unit_id=7, route=[[1, 1]])
        archived_stale = types.SimpleNamespace(ar_ord=1, ar_type="move", unit_id=999, route=[[2, 2]])
        pages = [page(4, 0, "allies", [archived_stale])]
        fake = ArchiveBackedTerminalHistory(pages, terminal_index=0)
        fake._ar_list = [live_record]
        game = types.SimpleNamespace(ar_list=[live_record])

        result = D["_history_from_view"](app_for(lambda: fake), HistoryView(game), limit=50)

        self.assertEqual(fake.set_on_turn_calls, [])
        self.assertEqual([row["ordinal"] for row in result["records"]], [50])
        self.assertNotIn("terminal_snapshot_reloaded_from_archive", result)
        self.assertTrue(result["complete"])

    def test_live_game_never_uses_terminal_archive_reload(self):
        pages = [
            page(11, 0, "allies", [types.SimpleNamespace(ar_ord=1, ar_type="move", unit_id=1)]),
            page(11, 1, "axis", [types.SimpleNamespace(ar_ord=2, ar_type="move", unit_id=2)]),
        ]
        fake = ArchiveBackedTerminalHistory(pages, terminal_index=1)
        game = types.SimpleNamespace(ar_list=[])
        result = D["_history_from_view"](
            app_for(lambda: fake), HistoryView(game, finished=False), limit=50
        )

        self.assertEqual(fake.set_on_turn_calls, [])
        self.assertEqual(result["mode"], "fog_safe")
        self.assertTrue(result["fog_redacted"])
        # Only the allied seat's earlier own action is visible.  The archived
        # terminal Axis page is not loaded and cannot leak across the fog gate.
        self.assertEqual([row["ordinal"] for row in result["records"]], [1])
        self.assertEqual(result["records"][0]["visibility"], "own_action")
        self.assertNotIn("terminal_snapshot_reloaded_from_archive", result)


if __name__ == "__main__":
    unittest.main()
