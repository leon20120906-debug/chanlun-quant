"""Timing for a forming third-class return uses its latest legal endpoint."""

import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path


PROJECT = Path(__file__).resolve().parents[1]
for directory in ("delivery/src", "rust_core/src"):
    sys.path.insert(0, str(PROJECT / directory))

from chan_bsp.online.third_class_watch_evidence import (  # noqa: E402
    build_third_watch_from_source,
)
from chan_bsp.online.visible_shadow_observer import _momentum  # noqa: E402


def stamp(index):
    return (datetime(2026, 1, 1) + timedelta(minutes=index)).strftime(
        "%Y-%m-%d %H:%M:%S"
    )


def leg(index, p1, p2, *, t1=None, t2=None, root=None, sure=True):
    return {
        "idx": index,
        "t1": t1 or stamp(index - 1),
        "t2": t2 or stamp(index),
        "p1": p1,
        "p2": p2,
        "low": min(p1, p2),
        "high": max(p1, p2),
        "direction": "up" if p2 > p1 else "down",
        "source_root_l0_segment_indices": [index if root is None else root],
        "source_level": "L0_input",
        "source_level_local_indices": [index],
        "is_sure": sure,
    }


class ThirdShadowTerminalEndpoint(unittest.TestCase):
    def case(self, *, boundary=115.0, confirm_active=False):
        upper = [
            leg(1, 120, 110, root=11),
            leg(2, 110, 125, root=12),
            leg(3, 125, 115, root=13),
            leg(4, 115, 90, root=14),
        ]
        center = {
            "end_seg_idx": 3,
            "leave_seg_idx": 4,
            "core_segment_indices": [1, 2, 3],
            "segment_indices": [1, 2, 3],
            "zd": boundary,
            "zg": 120.0,
        }
        anchor = leg(14, 115, 90, t1=stamp(3), t2=stamp(4), root=14)
        lower = [
            anchor,
            leg(15, 90, 110, t1=stamp(4), t2=stamp(5), root=15),
            leg(16, 110, 95, t1=stamp(5), t2=stamp(6), root=16),
            leg(17, 95, 108, t1=stamp(6), t2=stamp(8), root=17),
            leg(18, 108, 100, t1=stamp(8), t2=stamp(9), root=18),
            leg(19, 100, 107, t1=stamp(9), t2=stamp(10), root=19, sure=False),
        ]
        bars = [
            {"time": stamp(3), "low": 114.0, "high": 115.0, "close": 114.0},
            {"time": stamp(4), "low": 90.0, "high": 92.0, "close": 91.0},
            {"time": stamp(5), "low": 107.0, "high": 110.0, "close": 109.0},
            {"time": stamp(6), "low": 95.0, "high": 97.0, "close": 96.0},
            {"time": stamp(7), "low": 99.0, "high": 103.0, "close": 102.0},
            {"time": stamp(8), "low": 105.0, "high": 108.0, "close": 107.0},
            {"time": stamp(9), "low": 100.0, "high": 102.0, "close": 101.0},
            {"time": stamp(10), "low": 104.0, "high": 107.0, "close": 106.0},
        ]
        if confirm_active:
            bars.append(
                {"time": stamp(11), "low": 102.0, "high": 105.0, "close": 103.0}
            )
        strokes = []
        for idx, row in enumerate(lower[1:], 201):
            item = {**row, "idx": idx}
            item["begin_bar_idx"] = next(
                pos for pos, bar in enumerate(bars) if bar["time"] == row["t1"]
            )
            item["end_bar_idx"] = next(
                pos for pos, bar in enumerate(bars) if bar["time"] == row["t2"]
            )
            item["is_virtual"] = row["is_sure"] is False
            strokes.append(item)
        earlier_fractal = {
            "idx": 8,
            "type": "top",
            "confirmed": True,
            "invalidated": False,
            "valid": True,
            "middle": {
                "raw_begin_bar_idx": 5,
                "raw_end_bar_idx": 5,
                "time_begin": stamp(8),
                "time_end": stamp(8),
                "high": 108.0,
            },
            "right": {
                "raw_begin_bar_idx": 6,
                "raw_end_bar_idx": 6,
                "time_begin": stamp(9),
                "time_end": stamp(9),
            },
            "formed_at_bar_idx": 6,
            "formed_at_time": stamp(10),
        }
        active_fractal = {
            "idx": 10,
            "type": "top",
            "confirmed": True,
            "invalidated": False,
            "valid": True,
            "middle": {
                "raw_begin_bar_idx": 7,
                "raw_end_bar_idx": 7,
                "time_begin": stamp(10),
                "time_end": stamp(10),
                "high": 107.0,
            },
            "right": {
                "raw_begin_bar_idx": 8,
                "raw_end_bar_idx": 8,
                "time_begin": stamp(11),
                "time_end": stamp(11),
            },
            "formed_at_bar_idx": 8,
            "formed_at_time": stamp(12),
        }
        if confirm_active:
            strokes[-1]["is_sure"] = True
            strokes[-1]["is_virtual"] = False
        cutoff = 12 if confirm_active else 11
        terminal = {
            "schema_version": 1,
            "as_of_close_time": stamp(cutoff),
            "as_of_bar_time": stamp(cutoff - 1),
            "strokes": strokes,
            "fractals": [earlier_fractal, *([active_fractal] if confirm_active else [])],
        }
        return build_third_watch_from_source(
            centers=[center],
            by={row["idx"]: row for row in upper},
            known=upper,
            lower_rows=lower,
            closed_bars=bars,
            terminal_source=terminal,
            fractal=None,
            symbol="XAUUSD",
            base_level="1M",
            market_cutoff=stamp(cutoff),
            closed_bar_seq=cutoff,
            source_revision="source-11",
            last=bars[-1],
            histogram=1.0,
            period_seconds=60,
        )

    def test_unconfirmed_active_endpoint_does_not_fall_back_to_an_older_fractal(self):
        result = self.case()
        self.assertEqual(result["evaluation"]["status"], "ADMITTED")
        observation = result["observation"]
        self.assertEqual(
            [observation["current_extreme_time"], observation["current_extreme_price"]],
            [stamp(10), 107.0],
        )
        self.assertFalse(observation["fractal_valid"])
        self.assertEqual(
            observation["fractal"]["reason"],
            "forming_return_current_endpoint_unconfirmed",
        )
        self.assertEqual(observation["return_high"], 110.0)
        extraction = result["evaluation"]["source_extraction"]
        self.assertEqual(extraction["boundary_directional_extreme"], [stamp(5), 110.0])
        self.assertEqual(extraction["current_extreme"], [stamp(10), 107.0])

    def test_confirmed_active_endpoint_drives_timing_without_clipping_range(self):
        result = self.case(confirm_active=True)
        observation = result["observation"]
        self.assertEqual(
            [observation["current_extreme_time"], observation["current_extreme_price"]],
            [stamp(10), 107.0],
        )
        self.assertTrue(observation["fractal_valid"])
        self.assertEqual(observation["return_high"], 110.0)

    def test_whole_return_boundary_still_blocks_a_later_lower_endpoint(self):
        result = self.case(boundary=109.0)
        self.assertEqual(result["evaluation"]["status"], "BLOCKED")
        self.assertEqual(
            result["evaluation"]["reasons"],
            ["return_touched_or_crossed_fixed_boundary"],
        )
        self.assertEqual(result["observation"]["current_extreme_price"], 107.0)
        self.assertEqual(result["observation"]["return_high"], 110.0)

    def test_notice_timing_uses_the_selected_terminal_endpoint(self):
        observation = self.case(confirm_active=True)["observation"]
        previous = {
            "seq": 11,
            "open_time": stamp(10),
            "directional": 2.0,
            "delta": -1.0,
            "count": 1,
            "prepared_anchor": [stamp(10), 107.0],
            "closed_anchor": None,
        }
        decision, _ = _momentum(observation, previous, 2)
        self.assertTrue(decision["local_timing_ready"])
        self.assertTrue(decision["endpoint_fractal_valid"])
        self.assertNotIn("endpoint_fractal_missing_or_stale", decision["blockers"])


if __name__ == "__main__":
    unittest.main()
