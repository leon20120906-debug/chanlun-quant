"""Focused causal tests for the independent forming 3B/3S shadow path."""

import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
for directory in ("delivery/src", "rust_core/src"):
    sys.path.insert(0, str(PROJECT / directory))

from chan_bsp.online.third_class_watch_evidence import (  # noqa: E402
    _lower_projection_audit,
    build_third_watch_from_source,
)
from chan_bsp.online.third_class_forming_context import FIXED_CENTER_DEPARTURE_MODE  # noqa: E402
from chan_bsp.online.predictive_observation_view import _parse  # noqa: E402


def stamp(index):
    return (datetime(2026, 1, 1) + timedelta(minutes=index)).strftime(
        "%Y-%m-%d %H:%M:%S"
    )


def leg(index, p1, p2, *, roots=None, sure=True, low=None, high=None):
    roots = roots or [index]
    return {
        "idx": index,
        "t1": stamp(index - 1),
        "t2": stamp(index),
        "p1": p1,
        "p2": p2,
        "low": min(p1, p2) if low is None else low,
        "high": max(p1, p2) if high is None else high,
        "direction": "up" if p2 > p1 else "down",
        "source_root_l0_segment_indices": roots,
        "source_level": "L0_input",
        "source_level_local_indices": [index],
        "is_sure": sure,
    }


class FormingThirdWatch(unittest.TestCase):
    def case(
        self,
        *,
        mirror=False,
        touch=False,
        unknown=False,
        completed=False,
        completed_tail=False,
        check_formal_projection=False,
        no_center=False,
        confirmation_reentry=False,
        cutoff=17,
        pen_only=False,
        source_gap=False,
        pen_missing_indices=False,
        pen_index_jump=False,
        pen_joint_price=False,
        pen_internal_virtual=False,
        return_break_origin=False,
        auto_fractal=False,
        fixed_coordinates=False,
        source_mapping_switch=False,
        terminal_index_offset=0,
    ):
        upper = [
            leg(1, 120, 110, roots=[10]),
            leg(2, 110, 125, roots=[11]),
            leg(3, 125, 115, roots=[12]),
            leg(4, 115, 90, roots=[87, 88] if fixed_coordinates else [13, 14]),
        ]
        if fixed_coordinates:
            for row, root in zip(upper[:3], (84, 85, 86)):
                row["source_root_l0_segment_indices"] = [root]
        center = {
            "end_seg_idx": 3,
            "leave_seg_idx": 4,
            "core_segment_indices": [1, 2, 3],
            "segment_indices": [1, 2, 3],
            "zd": 110.0,
            "zg": 115.0,
        }
        anchor = leg(86 if fixed_coordinates else 14, 115, 90, roots=[88] if fixed_coordinates else [14])
        anchor["source_level_local_indices"] = [88 if fixed_coordinates else 14]
        anchor.update(t1=stamp(3), t2=stamp(4))
        lower = [
            anchor,
            leg(87 if fixed_coordinates else 15, 90, 98, roots=[89] if fixed_coordinates else [15]),
            leg(
                88 if fixed_coordinates else 16,
                98,
                95,
                roots=[90] if fixed_coordinates else [16],
                sure=None if unknown else False,
                low=95.0,
                high=98.0,
            ),
        ]
        lower[1]["source_level_local_indices"] = [89 if fixed_coordinates else 15]
        lower[2]["source_level_local_indices"] = [90 if fixed_coordinates else 16]
        lower[1].update(t1=stamp(4), t2=stamp(5))
        lower[2].update(t1=stamp(5), t2=stamp(6))
        if source_gap:
            lower[1]["source_root_l0_segment_indices"] = [
                lower[1]["source_root_l0_segment_indices"][0] + 1
            ]
        if source_mapping_switch:
            lower[2]["source_level_local_indices"][0] += 1
        if confirmation_reentry:
            lower[1]["is_sure"] = False
            lower[2]["is_sure"] = True
        if completed:
            upper.append(leg(5, 90, 100, roots=[15, 16]))
        if completed_tail:
            tail = leg(17, 100, 95, roots=[17], sure=False)
            tail.update(t1=stamp(5), t2=stamp(6))
            lower.append(tail)
        if mirror:
            def mirrored(row):
                copy = dict(row)
                for key in ("p1", "p2", "low", "high"):
                    copy[key] = 300 - row[key]
                copy["low"], copy["high"] = 300 - row["high"], 300 - row["low"]
                copy["direction"] = "up" if copy["p2"] > copy["p1"] else "down"
                return copy

            upper = [mirrored(row) for row in upper]
            lower = [mirrored(row) for row in lower]
            center = {**center, "zd": 185.0, "zg": 190.0}
        bars = [
            {"time": stamp(3), "low": 110.0, "high": 115.0, "close": 112.0},
            {"time": stamp(4), "low": 90.0, "high": 92.0, "close": 91.0},
            {"time": stamp(5), "low": 94.0, "high": 98.0, "close": 97.0},
            {"time": stamp(6), "low": 95.0, "high": 97.0, "close": 96.0},
            *[
                {"time": stamp(index), "low": 95.0, "high": 97.0, "close": 96.0}
                for index in range(7, 17)
            ],
        ]
        if touch:
            bars[-2]["high"] = 110.0
        if return_break_origin:
            bars[-2]["low"] = 85.0
        if mirror:
            bars = [
                {
                    **row,
                    "low": 300.0 - row["high"],
                    "high": 300.0 - row["low"],
                    "close": 300.0 - row["close"],
                }
                for row in bars
            ]
        strokes = [
            leg(201, 90, 98, roots=[201]),
            leg(202, 98, 95, roots=[202], sure=False),
        ]
        strokes[0].update(t1=stamp(4), t2=stamp(5))
        strokes[1].update(t1=stamp(5), t2=stamp(6))
        strokes[0].update(begin_bar_idx=1, end_bar_idx=2, is_virtual=False)
        strokes[1].update(begin_bar_idx=2, end_bar_idx=3, is_virtual=True)
        if pen_missing_indices:
            strokes[0].pop("begin_bar_idx")
        if pen_index_jump:
            strokes[1]["idx"] = 999
        if pen_joint_price:
            strokes[1]["p1"] = 103.0
        if pen_internal_virtual:
            strokes[0]["is_virtual"] = True
        if mirror:
            strokes = [mirrored(row) for row in strokes]
        extreme_price = 202.0 if mirror else 98.0
        fractal_kind = "bottom" if mirror else "top"
        price_key = "low" if mirror else "high"
        fractal = {
            "idx": 1,
            "type": fractal_kind,
            "confirmed": True,
            "invalidated": False,
            "valid": True,
            "middle": {
                "raw_begin_bar_idx": 2,
                "raw_end_bar_idx": 2,
                "time_begin": stamp(5),
                "time_end": stamp(5),
                price_key: extreme_price,
            },
            "right": {
                "raw_begin_bar_idx": 3,
                "raw_end_bar_idx": 3,
                "time_begin": stamp(6),
                "time_end": stamp(6),
            },
            "formed_at_bar_idx": 3,
            "formed_at_time": stamp(7),
        }
        if terminal_index_offset:
            for stroke in strokes:
                stroke["begin_bar_idx"] -= terminal_index_offset
                stroke["end_bar_idx"] -= terminal_index_offset
            fractal["middle"]["raw_begin_bar_idx"] -= terminal_index_offset
            fractal["middle"]["raw_end_bar_idx"] -= terminal_index_offset
            fractal["right"]["raw_begin_bar_idx"] -= terminal_index_offset
            fractal["right"]["raw_end_bar_idx"] -= terminal_index_offset
            fractal["formed_at_bar_idx"] -= terminal_index_offset
        terminal = {
            "schema_version": 1,
            "as_of_close_time": stamp(cutoff),
            "as_of_bar_time": stamp(16),
            "segments": [],
            "strokes": strokes,
            "fractals": [fractal],
        }
        lower_report = None
        if completed_tail:
            lower_report = {
                "final_units": [
                    {
                        "final_unit_id": 9,
                        "unit_type": "boundary_pending",
                        "completion_state": "forming",
                        "is_sure": False,
                        "segment_indices": [17],
                        "hard_structure_violations": [],
                    }
                ]
            }
        projected = None
        if check_formal_projection:
            # A single-source departure is already projected; the reverse tail stays open.
            for root, row in enumerate(upper, 11):
                row["source_root_l0_segment_indices"] = [root]
            lower_report = {"segments": lower}
            projected = [{**upper[-1], "confirmation_status": "confirmed",
                          "source_level_local_indices": [lower[0]["idx"]]}]
        return build_third_watch_from_source(
            centers=[] if no_center else [center],
            by={row["idx"]: row for row in upper},
            known=upper,
            lower_rows=lower[:1] if pen_only else lower,
            closed_bars=bars,
            terminal_source=terminal,
            fractal=None if auto_fractal else {"valid": False},
            symbol="XAUUSD",
            base_level="1M",
            market_cutoff=stamp(cutoff),
            closed_bar_seq=17,
            source_revision="source-17",
            last=bars[-1],
            histogram=1.5,
            period_seconds=60,
            lower_report=lower_report,
            formal_projections=projected,
        )

    def test_sell_and_mirrored_buy_use_full_forming_source(self):
        sell = self.case()
        buy = self.case(mirror=True)
        self.assertEqual(sell["evaluation"]["status"], "ADMITTED")
        self.assertEqual(sell["observation"]["bsp_code"], "3S")
        self.assertEqual(buy["evaluation"]["status"], "ADMITTED")
        self.assertEqual(buy["observation"]["bsp_code"], "3B")
        self.assertEqual(
            sell["evaluation"]["source_extraction"]["return_root_indices"],
            [15, 16],
        )
        self.assertEqual(
            sell["evaluation"]["source_extraction"]["return_source_confirmed"],
            [True, False],
        )
        self.assertFalse(sell["observation"]["return_structure_completed"])

    def test_formal_departure_still_allows_a_forming_first_return(self):
        for mirrored, code in [(False, "3S"), (True, "3B")]:
            with self.subTest(code=code):
                result = self.case(mirror=mirrored, check_formal_projection=True)
                self.assertEqual(result["evaluation"]["lower_projection_audit"]["status"], "verified")
                self.assertEqual(result["evaluation"]["status"], "ADMITTED")
                self.assertEqual(result["observation"]["bsp_code"], code)
                self.assertFalse(result["observation"]["return_structure_completed"])

    def test_whole_return_touch_is_hard_failure(self):
        result = self.case(touch=True)
        self.assertEqual(result["evaluation"]["status"], "BLOCKED")
        self.assertEqual(
            result["evaluation"]["reasons"],
            ["return_touched_or_crossed_fixed_boundary"],
        )
        self.assertEqual(
            result["evaluation"]["evidence_category"],
            "hard_rule_violation",
        )
        self.assertFalse(result["observation"]["price_position_ok"])

    def test_unknown_confirmation_is_missing_evidence(self):
        result = self.case(unknown=True)
        self.assertEqual(
            result["evaluation"]["reasons"],
            ["forming_return_confirmation_unknown"],
        )
        self.assertEqual(
            result["evaluation"]["evidence_category"],
            "causal_evidence_missing",
        )
        self.assertNotIn("observation", result)

    def test_completed_first_return_is_not_backfilled(self):
        result = self.case(completed=True, completed_tail=True)
        self.assertEqual(
            result["evaluation"]["reasons"],
            ["first_return_already_completed"],
        )
        self.assertEqual(
            result["evaluation"]["evidence_category"],
            "legal_but_completed_not_current_prediction",
        )
        self.assertNotIn("observation", result)
        audit = result["evaluation"]["same_level_chain_audit"]
        self.assertFalse(audit["forming_center_promotion_allowed"])
        self.assertEqual(
            audit["candidate_chains"][0]["state"],
            "completed_first_return",
        )
        lower = result["evaluation"]["visible_lower_tail_audit"]
        self.assertEqual(lower["status"], "verified")
        self.assertEqual(lower["visible_lower_root_range"], [17, 17])
        self.assertEqual(lower["visible_lower_confirmed"], [False])
        self.assertFalse(lower["same_level_projection_inferred"])
        projection = result["evaluation"]["lower_projection_audit"]
        self.assertEqual(projection["status"], "unavailable")
        self.assertEqual(projection["authoritative_same_level_sources_added"], 0)
        self.assertEqual(
            projection["same_level_chain_gap"],
            "formal_next_segments_unavailable",
        )
        self.assertFalse(projection["same_level_projection_inferred"])

    def test_projection_binds_report_indices_to_shifted_physical_roots(self):
        # The report-local indices, published indices and stable roots are three distinct coordinates.
        source = leg(1, 120, 100, roots=[101])
        tail = leg(2, 100, 110, roots=[102], sure=False)
        watch = [{**source, "idx": 21}, {**tail, "idx": 22}]
        anchor = {**source, "idx": 7, "source_level_local_indices": [1]}
        official = {**anchor, "confirmation_status": "confirmed"}
        report = {
            "segments": [source, tail],
            "final_units": [{"final_unit_id": 8, "unit_type": "boundary_pending",
                             "completion_state": "forming", "is_sure": False, "segment_indices": [2]}],
            "confirmed_l1_segments": [{**tail, "is_sure": True, "source_l0_segment_indices": [2],
                                       "confirmation_status": "accepted_from_l0_same_level_split"}],
        }
        audit = _lower_projection_audit(report, [anchor], watch, [official])
        self.assertEqual(audit["status"], "verified")
        self.assertEqual(audit["confirmed_l1_anchor_matches"], 1)
        self.assertEqual(audit["authority_confirmed_same_level_source_count_after_tail"], 0)
        self.assertEqual(audit["lower_parent_units_after_same_level_tail"][0]["source_root_range"], [102, 102])
        self.assertFalse(audit["lower_parent_units_after_same_level_tail"][0]["complete_lower_parent_only"])
        self.assertEqual(_lower_projection_audit(report, [anchor], watch, [])["status"], "unavailable")

    def test_missing_center_reports_lower_parent_without_promoting_it(self):
        result = self.case(completed=True, completed_tail=True, no_center=True)
        self.assertEqual(
            result["evaluation"]["reasons"],
            ["no_legal_observation_center"],
        )
        projection = result["evaluation"]["lower_projection_audit"]
        self.assertEqual(projection["status"], "unavailable")
        self.assertEqual(projection["authoritative_same_level_sources_added"], 0)
        self.assertFalse(projection["same_level_projection_inferred"])
        self.assertNotIn("observation", result)

    def test_confirmation_cannot_reenter_after_an_unconfirmed_atom(self):
        result = self.case(confirmation_reentry=True)
        self.assertEqual(
            result["evaluation"]["reasons"],
            ["forming_return_confirmation_reentry"],
        )
        self.assertEqual(
            result["evaluation"]["evidence_category"],
            "hard_rule_violation",
        )

    def test_closed_prefix_clock_rejects_future_cutoff_claim(self):
        result = self.case(cutoff=16)
        self.assertEqual(
            result["evaluation"]["reasons"],
            ["forming_return_closed_prefix_binding_invalid"],
        )
        self.assertNotIn("observation", result)

    def test_adjacent_native_pen_previews_before_a_new_l0_atom_exists(self):
        result = self.case(pen_only=True, auto_fractal=True)
        self.assertEqual(result["evaluation"]["status"], "ADMITTED")
        extraction = result["evaluation"]["source_extraction"]
        self.assertEqual(extraction["mode"], "adjacent_native_pen_suffix")
        self.assertEqual(extraction["return_root_indices"], [])
        self.assertEqual(extraction["return_source_indices"], [201, 202])
        self.assertEqual(extraction["return_source_confirmed"], [True, False])
        self.assertEqual(extraction["return_source_virtual"], [False, True])
        self.assertEqual(extraction["tail_phase"], "forming_provisional")
        self.assertTrue(result["observation"]["fractal_valid"])
        self.assertEqual(result["observation"]["fractal"]["extreme_time"], stamp(5))
        self.assertEqual(result["observation"]["fractal"]["extreme_price"], 98.0)
        self.assertEqual(result["observation"]["fractal"]["confirmed_at"], stamp(7))

    def test_native_pen_fractal_coordinates_follow_terminal_offset(self):
        result = self.case(
            pen_only=True,
            auto_fractal=True,
            terminal_index_offset=1,
        )
        self.assertEqual(result["evaluation"]["status"], "ADMITTED")
        self.assertTrue(result["observation"]["fractal_valid"])
        self.assertEqual(
            result["evaluation"]["source_extraction"]["timing_bar_index_offset"],
            1,
        )

    def test_full_lower_suffix_uses_confirmed_pen_fractal_before_segment_completion(self):
        result = self.case(auto_fractal=True)
        self.assertEqual(result["evaluation"]["status"], "ADMITTED")
        self.assertTrue(result["observation"]["fractal_valid"])
        self.assertEqual(
            result["evaluation"]["source_extraction"]["timing_source"],
            "confirmed_nonvirtual_native_pen",
        )

    def test_l0_coordinates_allow_fixed_published_index_offset(self):
        result = self.case(fixed_coordinates=True)
        self.assertEqual(result["evaluation"]["status"], "ADMITTED")
        extraction = result["evaluation"]["source_extraction"]
        self.assertEqual(extraction["return_root_indices"], [89, 90])
        self.assertEqual(extraction["return_source_indices"], [87, 88])
        self.assertEqual(
            extraction["source_coordinate_binding"]["anchor"],
            {"cursor": 86, "local": 88, "root": 88},
        )
        self.assertEqual(
            extraction["source_coordinate_binding"]["cursor_to_local_offset"],
            2,
        )

    def test_l0_coordinates_cannot_switch_mapping_inside_return(self):
        result = self.case(source_mapping_switch=True)
        self.assertEqual(
            result["evaluation"]["reasons"],
            ["forming_return_provenance_invalid"],
        )

    def test_native_pen_requires_physical_indices(self):
        result = self.case(pen_only=True, pen_missing_indices=True)
        self.assertEqual(
            result["evaluation"]["reasons"],
            ["native_stroke_bar_index_invalid"],
        )

    def test_native_pen_indices_must_be_contiguous(self):
        result = self.case(pen_only=True, pen_index_jump=True)
        self.assertEqual(
            result["evaluation"]["reasons"],
            ["forming_return_native_pen_idx_not_contiguous"],
        )

    def test_native_pen_joint_must_match_physical_price(self):
        result = self.case(pen_only=True, pen_joint_price=True)
        self.assertEqual(
            result["evaluation"]["reasons"],
            ["native_stroke_bar_price_mismatch"],
        )

    def test_internal_native_pen_must_be_confirmed_nonvirtual(self):
        result = self.case(pen_only=True, pen_internal_virtual=True)
        self.assertEqual(
            result["evaluation"]["reasons"],
            ["forming_return_native_pen_unconfirmed_or_virtual"],
        )

    def test_return_cannot_reverse_break_departure_origin(self):
        for mirror in (False, True):
            with self.subTest(mirror=mirror):
                result = self.case(mirror=mirror, return_break_origin=True)
                self.assertEqual(result["evaluation"]["status"], "BLOCKED")
                self.assertEqual(
                    result["evaluation"]["reasons"],
                    ["return_broke_departure_origin"],
                )
                self.assertFalse(result["observation"]["structure_ok"])
                from chan_bsp.online.visible_shadow_observer import _momentum
                timing, _ = _momentum(result["observation"], None, 2)
                self.assertIn("return_broke_departure_origin", timing["blockers"])
                self.assertNotIn("return_touched_or_crossed_fixed_boundary", timing["blockers"])

    def test_existing_lower_source_gap_cannot_fall_back_to_native_pen(self):
        result = self.case(source_gap=True)
        self.assertEqual(
            result["evaluation"]["reasons"],
            ["forming_return_provenance_invalid"],
        )
        self.assertNotIn("source_extraction", result["evaluation"])

    def fixed_center_case(self, *, mirror=False, unconfirmed=False, later_wick=False, touch=False):
        # Four confirmed upper legs already include the fixed three-member center.
        prices = [80, 110, 98, 108, 101, 120, 112, 130, 115]
        if mirror:
            prices = [300 - p for p in prices]
        lower = [leg(i, p1, p2, sure=i < (7 if unconfirmed else 8))
                 for i, (p1, p2) in enumerate(zip(prices, prices[1:]), 1)]
        known = lower[:4]
        centers, errors, _ = _parse(known)
        self.assertEqual(errors, [])
        self.assertEqual([c["segment_indices"] for c in centers], [[2, 3, 4]])
        lower_report = {
            "segments": lower,
            "final_units": [{
                "final_unit_id": 2, "unit_type": "boundary_pending", "completion_state": "forming",
                "is_sure": False, "direction": lower[4]["direction"], "segment_indices": [5, 6, 7, 8],
            }],
        }
        bars = []
        for i, price in enumerate(prices):
            at_low = (i % 2 == 0) != mirror
            bars.append({
                "time": stamp(i), "low": price if at_low else price - 1,
                "high": price + 1 if at_low else price, "close": price,
            })
        lo, hi = (183, 184) if mirror else (116, 117)
        if later_wick:
            lo, hi = (169, 184) if mirror else (116, 131)
        if touch:
            lo, hi = (183, 192) if mirror else (108, 117)
        bars.append({"time": stamp(9), "low": lo, "high": hi, "close": (lo + hi) / 2})
        terminal = {"schema_version": 1, "as_of_bar_time": stamp(9), "as_of_close_time": stamp(10)}
        return build_third_watch_from_source(
            centers=centers, by={row["idx"]: row for row in known}, known=known,
            lower_rows=lower, lower_report=lower_report,
            formal_projections=[{**known[-1], "confirmation_status": "confirmed"}],
            closed_bars=bars, terminal_source=terminal, fractal={"valid": False},
            symbol="TEST", base_level="1M", market_cutoff=stamp(10), closed_bar_seq=10,
            source_revision="synthetic", last=bars[-1], histogram=1.5, period_seconds=60,
        )

    def test_fixed_center_uses_shadow_departure_with_confirmed_roots_only(self):
        for mirror, code in [(False, "3B"), (True, "3S")]:
            with self.subTest(code=code):
                result = self.fixed_center_case(mirror=mirror)
                self.assertEqual(result["evaluation"]["status"], "ADMITTED", result["evaluation"])
                obs = result["observation"]
                proof = obs["independent_forming_context"]
                self.assertEqual(obs["bsp_code"], code)
                self.assertEqual(proof["mode"], FIXED_CENTER_DEPARTURE_MODE)
                self.assertEqual(proof["center_member_indices"], [2, 3, 4])
                self.assertEqual(proof["center_evidence"]["forming_members"], [])
                self.assertEqual(proof["departure_root_range"], [5, 7])
                self.assertEqual(proof["return_root_range"], [8, 8])
                self.assertFalse(proof["rights"]["completion_eligible"])
                self.assertFalse(obs["projection_eligible"])

    def test_fixed_center_rejects_unconfirmed_departure_and_wicks_after_it(self):
        for mirror in (False, True):
            for flags, reason in [
                ({"unconfirmed": True}, "independent_context_fixed_confirmed_departure_missing"),
                ({"later_wick": True}, "independent_context_fixed_departure_not_current_extreme"),
                ({"touch": True}, "return_touched_or_crossed_fixed_boundary"),
            ]:
                with self.subTest(mirror=mirror, reason=reason):
                    result = self.fixed_center_case(mirror=mirror, **flags)
                    evaluation = result["evaluation"]
                    self.assertEqual(evaluation["status"], "BLOCKED")
                    actual = evaluation["reasons"] if flags.get("touch") else [
                        evaluation["independent_forming_context"]["reason"]]
                    self.assertIn(reason, actual)


if __name__ == "__main__":
    unittest.main()
