"""Synthetic interface fixtures: verify new lane behavior, not market performance."""

import sys, tempfile, unittest, copy
from pathlib import Path
from datetime import datetime, timedelta

P = Path(__file__).resolve().parents[1]
for d in ("delivery/src", "rust_core/src", "tools", "scripts"):
    sys.path.insert(0, str(P / d))
from chan_bsp.online.visible_shadow_observer import VisibleShadowObserver
from chan_bsp.online.third_class_watch_evidence import build_third_watch
from chan_bsp.online.predictive_window_evidence import OBSERVATION_SCHEMA
from chan_bsp.online.predictive_window import PredictiveWindowObserver
from chan_bsp.online.predictive_observation_view import (
    _FIRST_VISIBLE_MOMENTUM_SCHEMA,
)


def stamp(i):
    return (datetime(2026, 1, 1) + timedelta(minutes=i)).strftime("%Y-%m-%d %H:%M:%S")


def clock(i):
    return {
        "as_of_bar_seq": i,
        "as_of_bar_close_time": stamp(i + 1),
        "generation_seq": i,
        "snapshot_revision": "s" + str(i),
        "rules_revision": "synthetic_test_v1",
    }


def bar(i):
    return {"time": stamp(i), "high": 99.0, "low": 97.0, "close": 98.0}


def evidence(i, obs=None, third=None):
    return {
        "as_of_close_time": stamp(i + 1),
        "source_revision": "s" + str(i),
        "observations": obs or [],
        "third_observations": third or [],
        "execution_allowed": False,
        "formal_bsp": False,
    }


def third(i, h, *, anchor=100.0, valid=True, price_ok=True):
    return {
        "opportunity_id": "third-test",
        "bsp_code": "3S",
        "side": "sell",
        "structure_level": "L1",
        "operation_level": "L1",
        "source_revision": "s" + str(i),
        "closed_bar_seq": i,
        "closed_bar_close_time": stamp(i + 1),
        "closed_bar_open_time": stamp(i),
        "period_seconds": 60,
        "histogram": h,
        "close": 98.0,
        "current_extreme_time": stamp(0),
        "current_extreme_price": anchor,
        "fractal_valid": valid,
        "fractal": {
            "valid": valid,
            "extreme_time": stamp(0),
            "extreme_price": anchor,
            "confirmed_at": stamp(1),
        },
        "boundary": 110.0,
        "return_low": 95.0,
        "return_high": 100.0 if price_ok else 110.0,
        "structure_ok": True,
        "price_position_ok": price_ok,
        "return_structure_completed": False,
        "identity": {"return_origin": [stamp(-2), 95.0]},
        "execution_allowed": False,
    }


def div(i, h, area):
    return {
        "schema_version": OBSERVATION_SCHEMA,
        "source_stage": "PREWATCH",
        "opportunity_id": "div-test",
        "symbol": "XAUUSD",
        "base_level": "1M",
        "structure_level": "L1",
        "operation_level": "L1",
        "bsp_code": "1S",
        "structure_type": "l1_visible_open_role",
        "side": "sell",
        "direction": "up",
        "comparison_fingerprint": "cmp",
        "c_origin_fingerprint": "origin",
        "closed_bar_seq": i,
        "closed_bar_open_time": stamp(i),
        "closed_bar_close_time": stamp(i + 1),
        "period_seconds": 60,
        "high": 99.0,
        "low": 97.0,
        "close": 98.0,
        "histogram": h,
        "macd_revision": "s" + str(i),
        "macd_periods": [24, 52, 18],
        "area_unit": "sum_abs_directional_histogram_per_closed_bar",
        "a_directional_area": 100.0,
        "c_struct_directional_area": 5.0,
        "c_visible_directional_area": area,
        "current_bar_directional_area": max(h, 0),
        "structure_ok": True,
        "structure_blockers": [],
        "price_position_ok": True,
        "price_position_blockers": [],
        "current_extreme_time": stamp(0),
        "current_extreme_price": 100.0,
        "fractal_valid": True,
        "fractal_extreme_time": stamp(0),
        "fractal_extreme_price": 100.0,
        "fractal_confirmed_at": stamp(1),
        "full_context_ok": False,
        "context_blockers": ["shadow_only"],
        "cost_gate_ok": None,
        "source_revision": "s" + str(i),
        "source_lane": "synthetic_fixture",
        "execution_allowed": False,
        "C_visible_complete": True,
        "C_structure_completed": False,
    }


def first_visible_momentum(observation, values):
    rows = [
        {
            "time": stamp(
                observation["closed_bar_seq"] - len(values) + 1 + offset
            ),
            "directional_histogram": value,
        }
        for offset, value in enumerate(values)
    ]
    from chan_bsp.online.predictive_window_evidence import _canonical_digest

    observation["_first_visible_momentum_evidence"] = {
        "schema_version": _FIRST_VISIBLE_MOMENTUM_SCHEMA,
        "opportunity_id": observation["opportunity_id"],
        "bsp_code": observation["bsp_code"],
        "side": observation["side"],
        "source_revision": observation["source_revision"],
        "macd_revision": observation["macd_revision"],
        "macd_periods": observation["macd_periods"],
        "area_unit": observation["area_unit"],
        "period_seconds": observation["period_seconds"],
        "c_start_exclusive": stamp(-18),
        "current_open_time": observation["closed_bar_open_time"],
        "phase_rows": rows,
        "complete_c_row_count": 20,
        "c_start_position": 10,
        "current_position": 30,
        "phase_start_position": 30 - len(rows) + 1,
        "phase_digest": _canonical_digest(
            "first-visible-momentum-phase", rows
        ),
        "historical_event_allowed": False,
        "prepared_anchor_allowed": False,
    }
    observation["c_area_start_exclusive"] = stamp(-18)
    observation["c_area_owned_bar_count"] = 20
    return observation


class Tests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name)
        self.obs = self.new()

    def tearDown(self):
        self.tmp.cleanup()

    def new(self):
        return VisibleShadowObserver(self.path, symbol="XAUUSD", base_level="1M", contraction_bars=2)

    def step(self, i, *, d=None, t=None, b=None):
        return self.obs.observe(evidence(i, [d] if d else [], [t] if t else []), clock(i), b or bar(i))

    def types(self, r):
        return [x["event_type"] for x in r["new_events"]]

    def test_third_no_area_requirement_positive(self):
        for i, h in enumerate((6.0, 5.0, 4.0)):
            r = self.step(i, t=third(i, h))
        self.assertIn("LOCAL_TIMING_SHADOW_NOTICE", self.types(r))
        self.assertTrue(r["results"][0]["local_timing_ready"])
        self.assertIsNone(r["results"][0]["projected_area_ratio"])
        self.assertFalse(r["execution_allowed"])

    def test_fixed_center_keeps_its_first_return(self):
        stages = {"FORECAST_SHADOW_NOTICE", "LOCAL_TIMING_SHADOW_NOTICE"}
        issued = []
        prices = [(109.0, 112.0), (112.0, 110.0), (110.0, 113.0)]
        for group, center_id in enumerate((0, 0, 1, 2, 2)):
            marks = []
            core = [[stamp(n - 10 + center_id), stamp(n - 9 + center_id), p1, p2]
                    for n, (p1, p2) in enumerate(prices)]
            for j, hist in enumerate((6.0, 5.0, 4.0)):
                i = group * 3 + j
                item = third(i, hist, price_ok=group != 3)
                item["opportunity_id"] = f"return-{group}"
                item["identity"].update(
                    core=core, zd=110.0, zg=112.0,
                    return_origin=[stamp(i - j - 2), 95.0],
                )
                frame = self.step(i, t=item)
                if group in (1, 4):
                    self.assertIn("fixed_center_first_return_already_observed", frame["results"][0]["blockers"])
                    self.assertFalse(frame["results"][0]["local_timing_ready"])
                marks += [e["event_type"] for e in frame["new_events"]
                          if e["event_type"] in stages]
            issued.append(marks)
        self.assertEqual([set(v) for v in issued], [stages, set(), stages, set(), set()])

    def test_third_timing_revisions_follow_the_last_delivered_endpoint(self):
        for sell in (True, False):
            with self.subTest(sell=sell):
                directory = self.path / ("sell" if sell else "buy")
                def opened():
                    return VisibleShadowObserver(directory, symbol="TEST", base_level="1M", contraction_bars=2)
                observer = opened()
                def send(i, hist, endpoint, at, bar_extreme, *, intact=True, oid="original", restore=False):
                    nonlocal observer
                    if restore:
                        observer = opened()
                    price = endpoint if sell else 200.0 - endpoint
                    b = bar(i)
                    b.update(high=bar_extreme if sell else 104.0,
                             low=96.0 if sell else 200.0 - bar_extreme, close=100.0)
                    item = third(i, hist if sell else -hist, anchor=price)
                    item.update(opportunity_id=oid, bsp_code="3S" if sell else "3B",
                                side="sell" if sell else "buy", close=100.0,
                                current_extreme_time=stamp(at), boundary=115.0 if sell else 85.0)
                    item["identity"].update(core=[[stamp(-6),stamp(-5),100.,110.],
                        [stamp(-5),stamp(-4),110.,104.],[stamp(-4),stamp(-3),104.,112.]],
                        zd=115.0 if sell else 80.0, zg=120.0 if sell else 85.0,
                        return_origin=[stamp(-2), 90.0 if sell else 110.0])
                    item["fractal"].update(extreme_time=stamp(at), confirmed_at=stamp(at+1))
                    item["source_extraction"]={"timing_endpoint_intact":intact}
                    return observer.observe(evidence(i, third=[item]),clock(i),b)
                def revisions(frame):
                    return [e for e in frame["new_events"] if e["event_type"]=="LOCAL_TIMING_REVISION_SHADOW_NOTICE"]
                send(0, 6, 102, 0, 102)
                send(1, 5, 102, 0, 101)
                first = next(e for e in send(2, 4, 102, 0, 101)["new_events"] if e["event_type"]=="LOCAL_TIMING_SHADOW_NOTICE")
                self.assertFalse(revisions(send(3, 3, 102, 0, 102)))
                # The wick breaks the first pivot. Merely being closer to the
                # boundary does not qualify an already broken replacement.
                self.assertFalse(revisions(send(4, 2.9, 103, 4, 104, intact=False)))
                revised=send(5, 2.8, 105, 5, 105)
                revision, = revisions(revised)
                self.assertEqual((revision["original_notice_id"],revision["replaces_event_id"],revision["revision_no"]),
                                 (first["event_id"],first["event_id"],1))
                self.assertEqual(revision["previous_anchor_broken_at"],stamp(5))
                self.assertFalse(revisions(send(5, 2.8, 105, 5, 105, restore=True)))
                self.assertFalse(revisions(send(6, 2.7, 104, 6, 106)))
                # A changed source ID alone cannot start a second sale or buy.
                send(7, 3., 107, 7, 107, oid="rebound-evidence")
                send(8, 2., 107, 7, 106, oid="rebound-evidence")
                again, = revisions(send(9, 1., 107, 7, 105, oid="rebound-evidence"))
                self.assertEqual((again["opportunity_id"],again["replaces_event_id"],again["revision_no"]),
                                 ("original",revision["event_id"],2))
                self.assertFalse(revisions(send(10, .9, 107, 7, 107, oid="rebound-evidence")))
                send(11, .8, 107, 7, 115, oid="rebound-evidence")
                self.assertFalse(revisions(send(12, .7, 110, 12, 110, oid="rebound-evidence")))

    def test_divergence_existing_area_core_positive(self):
        area = 5.0
        for i, h in enumerate((6.0, 5.0, 4.0)):
            area += h
            r = self.step(i, d=div(i, h, area))
        self.assertIn("LOCAL_TIMING_SHADOW_NOTICE", self.types(r))
        self.assertTrue(r["results"][0]["local_timing_ready"])
        self.assertLess(r["results"][0]["projected_area_ratio"], 1)

    def test_first_visible_divergence_uses_only_bound_closed_momentum(self):
        candidate = first_visible_momentum(div(2, 4.0, 15.0), [6.0, 5.0, 4.0])
        r = self.step(2, d=candidate)
        result = r["results"][0]
        self.assertEqual(result["contraction_count"], 2)
        self.assertTrue(result["first_visible_momentum_seed_applied"])
        self.assertIn("FORECAST_SHADOW_NOTICE", self.types(r))
        self.assertIn("LOCAL_TIMING_SHADOW_NOTICE", self.types(r))
        self.assertTrue(
            result["decision_evidence"]["first_visible_momentum_seed_applied"]
        )
        self.assertFalse(
            result["decision_evidence"]["first_visible_momentum"][
                "historical_event_allowed"
            ]
        )

        direct = PredictiveWindowObserver(
            self.path / "ordinary" / "state.json",
            symbol="XAUUSD",
            base_level="1M",
            contraction_bars=2,
        )
        untrusted = first_visible_momentum(
            div(2, 4.0, 15.0), [9.0, 6.0, 4.0]
        )
        ordinary = direct.observe_frame(
            observations=[untrusted], clock=clock(2)
        )
        self.assertEqual(ordinary["results"][0]["contraction_count"], 0)
        self.assertFalse(ordinary["results"][0]["forecast_ready"])

    def test_touch_rejects(self):
        for i, h in enumerate((6.0, 5.0, 4.0)):
            r = self.step(i, t=third(i, h, price_ok=False))
        self.assertFalse(r["results"][0]["local_timing_ready"])
        self.assertNotIn("LOCAL_TIMING_SHADOW_NOTICE", self.types(r))

    def test_fractal_alone_does_not_fire(self):
        for i, h in enumerate((4.0, 5.0, 6.0)):
            r = self.step(i, t=third(i, h))
        self.assertFalse(r["results"][0]["local_timing_ready"])

    def test_no_fractal_no_timing(self):
        for i, h in enumerate((6.0, 5.0, 4.0)):
            r = self.step(i, t=third(i, h, valid=False))
        self.assertFalse(r["results"][0]["local_timing_ready"])

    def test_restart_duplicate_and_once_only(self):
        for i, h in enumerate((6.0, 5.0, 4.0)):
            r = self.step(i, t=third(i, h))
        self.obs = self.new()
        r = self.step(2, t=third(2, 4.0))
        self.assertTrue(r["duplicate"])
        self.assertEqual(r["new_events"], [])
        self.step(3)
        self.step(4, t=third(4, 6.0))
        self.step(5, t=third(5, 5.0))
        r = self.step(6, t=third(6, 4.0))
        self.assertTrue(r["results"][0]["local_timing_ready"])
        self.assertNotIn("LOCAL_TIMING_SHADOW_NOTICE", self.types(r))

    def test_missing_source_and_broken_anchor_kept(self):
        self.step(0, t=third(0, 6.0))
        self.step(1, t=third(1, 5.0))
        self.step(2, t=third(2, 4.0))
        b = bar(3)
        b["high"] = 101.0
        r = self.step(3, b=b)
        self.assertIn("SOURCE_DISAPPEARED", self.types(r))
        self.assertIn("ANCHOR_BROKEN", self.types(r))
        self.assertIn("LOCAL_TIMING_QUALIFICATION_LOST", self.types(r))

    def test_revision_does_not_erase_old_anchor(self):
        self.step(0, t=third(0, 6.0))
        b = bar(1)
        b["high"] = 101.0
        r = self.step(1, t=third(1, 5.0, anchor=101.0), b=b)
        self.assertIn("ANCHOR_REVISED", self.types(r))
        self.assertIn("ANCHOR_BROKEN", self.types(r))

    def test_future_anchor_rejected(self):
        o = third(0, 6.0)
        o["current_extreme_time"] = stamp(2)
        with self.assertRaisesRegex(ValueError, "future_anchor"):
            self.step(0, t=o)

    def test_gap_resets_phase(self):
        self.step(0, t=third(0, 6.0))
        self.step(1, t=third(1, 5.0))
        r = self.step(3, t=third(3, 4.0))
        self.assertFalse(r["results"][0]["local_timing_ready"])


class ThirdRelation(unittest.TestCase):
    def leg(self, idx, p1, p2, sure=True):
        return {
            "idx": idx,
            "t1": stamp(idx - 1),
            "t2": stamp(idx),
            "p1": p1,
            "p2": p2,
            "low": min(p1, p2),
            "high": max(p1, p2),
            "direction": "up" if p2 > p1 else "down",
            "source_root_l0_segment_indices": [idx],
            "is_sure": sure,
        }

    def make(self, mirror=False, touch=False):
        rows = [
            self.leg(1, 120, 110),
            self.leg(2, 110, 125),
            self.leg(3, 125, 115),
            self.leg(4, 115, 90),
            self.leg(5, 90, 110 if touch else 100, False),
        ]
        zd, zg = 110.0, 115.0
        if mirror:
            rows = [self.leg(r["idx"], 300 - r["p1"], 300 - r["p2"], r["is_sure"]) for r in rows]
            zd, zg = 185.0, 190.0
        center = {
            "end_seg_idx": 3,
            "leave_seg_idx": 4,
            "core_segment_indices": [1, 2, 3],
            "segment_indices": [1, 2, 3],
            "zd": zd,
            "zg": zg,
        }
        return build_third_watch(
            centers=[center],
            by={r["idx"]: r for r in rows},
            known=rows[:4],
            leg=rows[-1],
            fractal={"valid": False},
            symbol="XAUUSD",
            base_level="1M",
            market_cutoff=stamp(6),
            closed_bar_seq=5,
            source_revision="s5",
            last=bar(5),
            histogram=1.0,
            period_seconds=60,
        )

    def test_third_sell_mirror(self):
        self.assertEqual(self.make()["observation"]["bsp_code"], "3S")
        self.assertEqual(self.make(True)["observation"]["bsp_code"], "3B")

    def test_exact_touch_both_sides(self):
        self.assertFalse(self.make(touch=True)["observation"]["price_position_ok"])
        self.assertFalse(self.make(mirror=True, touch=True)["observation"]["price_position_ok"])


class MergeContracts(unittest.TestCase):
    def test_retry_keeps_receipt_time_out_of_market_identity(self):
        with tempfile.TemporaryDirectory() as directory:
            options = dict(symbol="XAUUSD", base_level="1M", contraction_bars=2)
            first = div(0, 6.0, 11.0)
            first["received_at"] = "2026-12-01T01:00:00Z"
            frame = evidence(0, [first])
            VisibleShadowObserver(directory, **options).observe(frame, clock(0), bar(0))
            first["received_at"] = "2026-12-01T02:00:00Z"
            repeated = VisibleShadowObserver(directory, **options).observe(frame, clock(0), bar(0))
            self.assertTrue(repeated["duplicate"])
            self.assertEqual(repeated["new_events"], [])

    def test_rejects_wrong_bar_even_without_an_opportunity(self):
        with tempfile.TemporaryDirectory() as directory:
            ledger = VisibleShadowObserver(directory, symbol="XAUUSD", base_level="1M", contraction_bars=2)
            with self.assertRaisesRegex(ValueError, "closed_bar_clock_mismatch"):
                ledger.observe(evidence(0), clock(0), bar(1))
            candidate = third(0, 6.0)
            candidate["closed_bar_open_time"] = stamp(-1)
            with self.assertRaisesRegex(ValueError, "third_closed_bar_binding_mismatch"):
                ledger.observe(evidence(0, third=[candidate]), clock(0), bar(0))
            self.assertFalse(ledger.core.snapshot()["last_clock"])
            result = ledger.observe(evidence(0, third=[third(0, 6.0)]), clock(0), bar(0))
            self.assertEqual(len(result["results"]), 1)

    def test_requires_fresh_output_outside_project_and_publication(self):
        from shadow_replay_output import new_shadow_directory

        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            with self.assertRaises(ValueError):
                new_shadow_directory(P / "var" / "nested_live")
            with self.assertRaises(ValueError):
                new_shadow_directory(base / "published" / "new", base / "published")
            self.assertFalse((base / "published").exists())
            dest = new_shadow_directory(base / "offline")
            with self.assertRaises(FileExistsError):
                new_shadow_directory(dest)

    def test_shadow_failure_is_reported_after_original_verification(self):
        import json
        from nested_predictive_replay import PredictiveReplay

        with tempfile.TemporaryDirectory() as directory:
            dest = Path(directory)
            replay = PredictiveReplay(
                dest, symbol="XAUUSD", base_level="1M", contraction_bars=2, visible_shadow=True
            )
            replay.visible_failure = {"market_cutoff": stamp(1), "error": "simulated failed frame"}
            with self.assertRaises(SystemExit):
                replay.finish()

            def status(lane):
                return json.loads((dest / lane / "verification.json").read_bytes())["status"]

            self.assertEqual(status("predictive_window"), "ok")
            self.assertEqual(status("predictive_visible_shadow"), "blocked")


if __name__ == "__main__":
    unittest.main()
