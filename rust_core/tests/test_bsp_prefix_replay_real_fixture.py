from __future__ import annotations

import json
import sys
import csv
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))


def test_real_zero_based_prefix_replay_never_uses_future_l0_roots() -> None:
    from chan_bsp.bundle import build_official_bsp_event_bundle
    from mt5_sync_support.higher_level import (
        build_l0_to_l4_delivery,
        validate_l0_to_l4_sidepath_bundle,
    )

    source = ROOT / "test_data" / "sync_test" / "_tmp.json"
    l0_segments = json.loads(source.read_text(encoding="utf-8"))["segments"]

    for prefix_count in (140, 280, len(l0_segments)):
        official = build_l0_to_l4_delivery(
            l0_segments[:prefix_count], symbol="PREFIX", base_level="1M"
        )
        validation = validate_l0_to_l4_sidepath_bundle(official)
        assert validation["passed"] is True, validation["errors"]

        cutoff = prefix_count - 1
        payload = build_official_bsp_event_bundle(
            bundle=official,
            symbol="PREFIX",
            base_level="1M",
            klines=[],
            contract_validation=validation,
        )

        assert payload["status"] == "ok"
        assert payload["as_of_root_l0_idx"] == cutoff
        assert payload["triggered_count"] == 0
        for event in payload["events"]:
            assert event["as_of"]["root_l0_idx"] == cutoff
            critical_roots = event["critical_leg"]["root_l0_segment_indices"]
            assert critical_roots
            assert max(critical_roots) <= cutoff
            for step in event["confirmation_path"]:
                assert max(step["root_l0_segment_indices"]) <= cutoff


def test_real_zero_based_fixture_builds_bsp_from_strict_parent_scoped_centers() -> None:
    from chan_bsp.bundle import build_official_bsp_event_bundle
    from mt5_sync_support.higher_level import (
        build_l0_to_l4_delivery,
        validate_l0_to_l4_sidepath_bundle,
    )

    fixture_dir = ROOT / "test_data" / "sync_test"
    l0_segments = json.loads((fixture_dir / "_tmp.json").read_text(encoding="utf-8"))["segments"]
    with (fixture_dir / "EURUSD_1M_klines.csv").open(encoding="utf-8", newline="") as handle:
        klines = list(csv.DictReader(handle))

    official = build_l0_to_l4_delivery(l0_segments, symbol="EURUSD", base_level="1M")
    validation = validate_l0_to_l4_sidepath_bundle(official)
    payload = build_official_bsp_event_bundle(
        bundle=official,
        symbol="EURUSD",
        base_level="1M",
        klines=klines,
        contract_validation=validation,
    )

    assert validation["passed"] is True, validation["errors"]
    assert payload["status"] == "ok"
    assert payload["macd_diagnostics"] == {
        "status": "ok",
        "errors": [],
        "levels": ["L0", "L1", "L2", "L3"],
    }
    assert payload["counts_by_family"] == {"first": 0, "second": 0, "third": 0}
    assert payload["historical_morphology_counts_by_family"] == {
        "first": 0,
        "second": 0,
        "third": 1,
    }
    assert {
        event["target_level"]
        for event in payload["historical_morphology_events"]
    } == {"L1"}
    assert payload["triggered_count"] == 0
    event = payload["historical_morphology_events"][0]
    assert event["bsp_code"] == "3S"
    assert event["event_time"] == "2024-01-19 03:38:00"
    assert event["analysis_state"] == "MORPHOLOGY_CONFIRMED"
    assert event["center"]["content_fingerprint"].startswith("center_")
    assert event["center"]["parent_fingerprint"].startswith("sha256:")
    assert event["center"]["core_root_l0_segment_indices"]
    referenced_center = official["centers_by_level"]["L1"][event["center"]["center_id"]]
    assert referenced_center["parent_level"] == "L2"
    assert referenced_center["parent_segment_name"] == "L2.11"
    assert referenced_center["scope_rule"] == "rescan_from_scratch_inside_one_final_parent_segment"
