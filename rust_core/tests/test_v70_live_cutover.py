"""Integration checks for the exclusive live V70 MT5 signal route."""
from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from chan_recursive_engine.notify.mt5_signal_push import collect_mt5_signal_items_from_manifest
from chan_recursive_engine.production_api import validate_mt5_output_contract
from mt5_sync_support import higher_level
from mt5_sync_support.live_bsp_publication import build_live_publication

ROOT = Path(__file__).resolve().parents[2]
STUB = "XAUUSD_KL_TYPE_K_1M"


def bar(minute):
    return {"time": f"2026-05-14 20:{minute:02}:00", "open": 4671.0,
            "close": 4671.0, "high": 4672.0, "low": 4670.0}


def snapshot(stage, kind="3B"):
    return {
        "schema_version": "chan_live_bsp_snapshot_v1", "symbol": "XAUUSD", "base_level": "1M",
        "as_of_price": 4671.0, "dimension_1_trend_state": {},
        "dimension_2_bsp_expectation": {"primary": {
            "bsp_type": kind, "side": "buy", "stage": stage, "formal_trend_bsp": kind == "3B",
            "invalidation_price": 4660.0, "anchor_evidence": {"center": 1},
        }},
        "dimension_3_interval_nesting": {"steps": []},
    }


class LiveCutover(unittest.TestCase):
    def build(self, minute, prior, stage, *, proven=True, native=True, alerts=True, kind="3B"):
        with patch("chan_bsp.live_generator.generate_live_bsp_snapshot", return_value=snapshot(stage, kind)):
            return build_live_publication(
                bundle={"mt5_generation": {"revision": "sha256:" + "a" * 64}},
                klines=[bar(minute)], native={"source": "test"} if native else None,
                prior=prior, symbol="XAUUSD", base_level="1M", allow_alerts=alerts, closed_prefix_proven=proven,
            )

    def test_bootstrap_warning_silent_then_new_trigger_emitted_once(self):
        first = self.build(22, {}, "DIVERGENCE_WARNING")
        self.assertFalse(first["display"]["warning_markers"][0]["alert_eligible"])
        new = self.build(23, first["state"], "TRIGGERED")
        mark = new["display"]["markers"][0]
        self.assertTrue(mark["alert_eligible"])
        self.assertEqual(mark["signal_time"], "2026-05-14 20:24:00")
        self.assertFalse(mark["execution_allowed"])
        self.assertEqual(new["display"]["history_markers"], [])
        self.assertEqual(new["signal_bundle"]["bsp_events"]["events"], [])
        restarted = json.loads(json.dumps(new["state"]))
        same = self.build(23, restarted, "TRIGGERED")
        self.assertFalse(same["display"]["markers"][0]["alert_eligible"])
        next_ = self.build(24, same["state"], "TRIGGERED")
        self.assertFalse(next_["display"]["markers"][0]["alert_eligible"])

    def test_missing_gap_replay_and_regression_do_not_alert(self):
        first = self.build(22, {}, "WATCH_ZONE")
        for result in (
            self.build(24, first["state"], "TRIGGERED"),
            self.build(23, first["state"], "TRIGGERED", alerts=False),
        ):
            self.assertFalse(result["display"]["markers"][0]["alert_eligible"])
        unproven = self.build(23, first["state"], "TRIGGERED", proven=False)
        self.assertEqual(unproven["display"]["status"], "unavailable")
        self.assertEqual(unproven["display"]["markers"], [])
        absent = self.build(23, first["state"], "TRIGGERED", native=False)
        self.assertEqual(absent["display"]["markers"], [])
        regressed = self.build(21, first["state"], "TRIGGERED")
        self.assertEqual(regressed["display"]["status"], "unavailable")
        self.assertEqual(regressed["state"]["last_bar_open"], bar(22)["time"])

    def test_actual_publication_uses_live_display_and_commits_bound_receipt(self):
        rows = json.loads((ROOT / "delivery/tests/fixtures/v70_earlier_extreme_gold_pressure.json").read_text())
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            symbol_dir, mt5_dir = root / "symbol", root / "mt5"
            symbol_dir.mkdir()
            mt5_dir.mkdir()
            result = higher_level.run_sidepath_high_level(
                rows, symbol="XAUUSD", base_level="1M", stub=STUB,
                symbol_dir=symbol_dir, mt5_dir=mt5_dir, mode="sidepath", force_full=True,
                klines=[bar(22)], _closed_klines_proven=True,
            )
            self.assertEqual((result["status"], result["signal_status"]), ("published", "ok"))
            output = json.loads((mt5_dir / (STUB + "_fractal_bsp.json")).read_text())
            self.assertEqual(output["analysis_path"], "v70_right_edge_live_bsp")
            self.assertEqual(output["history_markers"], [])
            self.assertTrue(output["live_bsp_panel"])
            self.assertEqual(validate_mt5_output_contract(mt5_dir, [STUB])[0], [])
            receipt = json.loads(higher_level._publication_receipt_path(symbol_dir, STUB).read_text())
            self.assertTrue(higher_level._bsp_receipt_rules_are_current(receipt))
            self.assertTrue(any(x["name"] == STUB + "_live_bsp.json" for x in receipt["required_files"]))
            # A failed chart transaction must not leave a new cursor or
            # Telegram snapshot visible.
            display_path = mt5_dir / (STUB + "_fractal_bsp.json")
            state_path = symbol_dir / (STUB + "_fractal_bsp_state.json")
            snapshot_path = symbol_dir / (STUB + "_live_bsp.json")
            before = {p: p.read_bytes() for p in (display_path, state_path, snapshot_path)}
            with patch("mt5_sync_support.fractal_publication.stage_fractal_bsp_display",
                       side_effect=RuntimeError("test publication fault")):
                with self.assertRaisesRegex(RuntimeError, "test publication fault"):
                    higher_level.run_sidepath_high_level(
                        rows, symbol="XAUUSD", base_level="1M", stub=STUB,
                        symbol_dir=symbol_dir, mt5_dir=mt5_dir, mode="sidepath", force_full=True,
                        klines=[bar(22), bar(23)], _closed_klines_proven=True,
                    )
            self.assertEqual({p: p.read_bytes() for p in before}, before)

    def test_notification_ignores_legacy_payloads_and_nonformal_is_watch_only(self):
        first = self.build(22, {}, "WATCH_ZONE", kind="PZBC_B")
        next_ = self.build(23, first["state"], "TRIGGERED", kind="PZBC_B")
        self.assertFalse(next_["display"]["markers"])
        self.assertEqual(next_["display"]["warning_markers"][0]["bsp_code"], "PZBC_B")
        self.assertEqual(next_["snapshot"]["journal_reconciliation"]["alert_stage"], "warning")
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "bsp.json"
            path.write_text(json.dumps(next_["snapshot"]), encoding="utf8")
            files = {"local_bsp_flow_json": str(path), "local_ea_signal_json": str(path)}
            manifest = {"results": [{"ok": True, "manifest": {
                "symbol": "XAUUSD", "base_level": "1M", "files": files, "actual_range": {"end": bar(23)["time"]}
            }}]}
            self.assertEqual(collect_mt5_signal_items_from_manifest(manifest), [])
            files["local_live_bsp_json"] = str(path)
            items = collect_mt5_signal_items_from_manifest(manifest, max_age_minutes_by_action={"prepare": 1})
            self.assertEqual([item.action for item in items], ["prepare"])
            self.assertEqual(items[0].setup_type, "PZBC_B")


if __name__ == "__main__":
    unittest.main()
