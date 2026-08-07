from __future__ import annotations

import sys
from copy import deepcopy
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))


def _l0(
    idx: int,
    *,
    direction: str,
    p1: float,
    p2: float,
    t1: str,
    t2: str,
    is_sure: bool,
) -> dict:
    return {
        "idx": idx,
        "direction": direction,
        "p1": p1,
        "p2": p2,
        "low": min(p1, p2),
        "high": max(p1, p2),
        "t1": t1,
        "t2": t2,
        "is_sure": is_sure,
        "source_root_l0_segment_indices": [idx],
    }


def _sell_fixture() -> tuple[dict, list[dict], dict[int, dict], list[dict]]:
    rows = [
        _l0(
            1,
            direction="up",
            p1=100,
            p2=110,
            t1="2026-01-01 09:00:00",
            t2="2026-01-01 09:03:00",
            is_sure=True,
        ),
        _l0(
            2,
            direction="down",
            p1=110,
            p2=104,
            t1="2026-01-01 09:03:00",
            t2="2026-01-01 09:06:00",
            is_sure=True,
        ),
        _l0(
            3,
            direction="up",
            p1=104,
            p2=112,
            t1="2026-01-01 09:06:00",
            t2="2026-01-01 09:09:00",
            is_sure=False,
        ),
    ]
    revision = "sha256:current-prefix-only"
    metrics = {
        1: {
            "positive_area": 10.0,
            "macd_positive_peak": 4.0,
            "dif_high": 5.0,
            "dea_high": 4.0,
            "bar_count": 3,
            "segment_idx": 1,
            "segment_t1": rows[0]["t1"],
            "segment_t2": rows[0]["t2"],
            "source_root_l0_segment_indices": [1],
            "macd_revision": revision,
        },
        3: {
            "positive_area": 3.5,
            "macd_positive_peak": 1.5,
            "dif_high": 2.0,
            "dea_high": 1.0,
            "bar_count": 3,
            "segment_idx": 3,
            "segment_t1": rows[2]["t1"],
            "segment_t2": rows[2]["t2"],
            "source_root_l0_segment_indices": [3],
            "macd_revision": revision,
        },
    }
    macd_rows = [
        {
            "time": "2026-01-01 09:01:00",
            "macd": 3.0,
            "dif": 4.0,
            "dea": 2.5,
        },
        {
            "time": "2026-01-01 09:02:00",
            "macd": 4.0,
            "dif": 5.0,
            "dea": 3.0,
        },
        {
            "time": "2026-01-01 09:03:00",
            "macd": 3.0,
            "dif": 4.5,
            "dea": 3.0,
        },
        {
            "time": "2026-01-01 09:07:00",
            "macd": 1.0,
            "dif": 1.5,
            "dea": 1.0,
        },
        {
            "time": "2026-01-01 09:08:00",
            "macd": 1.5,
            "dif": 2.0,
            "dea": 1.25,
        },
        {
            "time": "2026-01-01 09:09:00",
            "macd": 1.0,
            "dif": 1.8,
            "dea": 1.3,
        },
    ]
    tail = {
        "direction": "up",
        "t1": rows[0]["t1"],
        "t2": rows[-1]["t2"],
        "root_l0_segment_indices": [1, 2, 3],
    }
    return tail, rows, metrics, macd_rows


def _mirror_buy(
    tail: dict,
    rows: list[dict],
    metrics: dict[int, dict],
    macd_rows: list[dict],
) -> tuple[dict, list[dict], dict[int, dict], list[dict]]:
    mirrored_rows = deepcopy(rows)
    for row in mirrored_rows:
        row["direction"] = "down" if row["direction"] == "up" else "up"
        row["p1"] = 220.0 - float(row["p1"])
        row["p2"] = 220.0 - float(row["p2"])
        row["low"] = min(row["p1"], row["p2"])
        row["high"] = max(row["p1"], row["p2"])
    mirrored_metrics: dict[int, dict] = {}
    for idx, metric in metrics.items():
        mirrored_metrics[idx] = {
            "negative_area": metric["positive_area"],
            "macd_negative_peak_abs": metric["macd_positive_peak"],
            "dif_low": -float(metric["dif_high"]),
            "dea_low": -float(metric["dea_high"]),
            "bar_count": metric["bar_count"],
            "segment_idx": metric["segment_idx"],
            "segment_t1": metric["segment_t1"],
            "segment_t2": metric["segment_t2"],
            "source_root_l0_segment_indices": list(
                metric["source_root_l0_segment_indices"]
            ),
            "macd_revision": metric["macd_revision"],
        }
    mirrored_macd = [
        {
            **row,
            "macd": -float(row["macd"]),
            "dif": -float(row["dif"]),
            "dea": -float(row["dea"]),
        }
        for row in macd_rows
    ]
    return (
        {**tail, "direction": "down"},
        mirrored_rows,
        mirrored_metrics,
        mirrored_macd,
    )


def _warning_setup(
    *,
    bsp_code: str,
    bsp_family: str,
    side: str,
    tail: dict,
    prewatch: bool,
) -> dict:
    event = {
        "schema_version": "chan_bsp_prospective_setup_v1",
        "event_id": f"prospective-{bsp_code.lower()}",
        "event_revision": f"sha256:{bsp_code.lower()}",
        "symbol": "XAUUSD",
        "base_level": "1M",
        "target_level": "L1",
        "locator_level": "L0",
        "bsp_family": bsp_family,
        "bsp_code": bsp_code,
        "side": side,
        "structure_time": tail["t1"],
        "event_time": tail["t2"],
        "prospective_tail": tail,
        "revisions": {"bsp_rules_revision": "test-six-class-rules"},
    }
    if prewatch:
        event.update(
            {
                "analysis_state": "PREWATCH",
                "watch_stage_eligibility": {
                    "status": "PREWATCH",
                    "reason": "official_l0_movement_not_formed",
                },
            }
        )
    return event


@pytest.mark.parametrize(
    ("bsp_code", "bsp_family", "side"),
    [
        ("1B", "first", "buy"),
        ("1S", "first", "sell"),
        ("2B", "second", "buy"),
        ("2S", "second", "sell"),
        ("3B", "third", "buy"),
        ("3S", "third", "sell"),
    ],
)
def test_watch_and_prewatch_builders_cover_all_six_l1_bsp_codes(
    bsp_code: str,
    bsp_family: str,
    side: str,
) -> None:
    from chan_bsp.online.macd_early_warning import (
        build_macd_early_warning_observations,
        build_macd_prewatch_warning_observations,
    )

    sell_fixture = _sell_fixture()
    fixture = _mirror_buy(*sell_fixture) if side == "buy" else sell_fixture
    tail, rows, metrics, macd_rows = fixture
    common = {
        "l0_rows": rows,
        "l0_macd_metrics_by_idx": metrics,
        "macd_rows": macd_rows,
        "as_of_root_l0_idx": 3,
        "snapshot_revision": "sha256:six-class-prefix",
    }

    watch = build_macd_early_warning_observations(
        prospective_tail_setups=[
            _warning_setup(
                bsp_code=bsp_code,
                bsp_family=bsp_family,
                side=side,
                tail=tail,
                prewatch=False,
            )
        ],
        **common,
    )
    prewatch = build_macd_prewatch_warning_observations(
        prewatch_tail_setups=[
            _warning_setup(
                bsp_code=bsp_code,
                bsp_family=bsp_family,
                side=side,
                tail=tail,
                prewatch=True,
            )
        ],
        **common,
    )

    assert [row["display_code"] for row in watch] == [f"{bsp_code}?"]
    assert [row["display_code"] for row in prewatch] == [f"{bsp_code}~"]
    assert watch[0]["bsp_family"] == prewatch[0]["bsp_family"] == bsp_family
    assert watch[0]["side"] == prewatch[0]["side"] == side
    assert watch[0]["source_hypothesis_id"] == (
        prewatch[0]["source_hypothesis_id"]
    )
    assert watch[0]["prediction_id"] != prewatch[0]["prediction_id"]
    assert watch[0]["can_enter_formal_state_machine"] is False
    assert prewatch[0]["can_enter_formal_state_machine"] is False
    assert watch[0]["can_seed_realtime_first_class_anchor_ledger"] is False
    assert prewatch[0]["can_seed_realtime_first_class_anchor_ledger"] is False


def test_warning_builder_blocks_family_side_code_contract_mismatch() -> None:
    from chan_bsp.online.macd_early_warning import (
        build_macd_prewatch_warning_observations,
    )

    tail, rows, metrics, macd_rows = _mirror_buy(*_sell_fixture())
    diagnostics: list[dict] = []
    invalid = _warning_setup(
        bsp_code="3B",
        bsp_family="first",
        side="buy",
        tail=tail,
        prewatch=True,
    )

    observations = build_macd_prewatch_warning_observations(
        prewatch_tail_setups=[invalid],
        l0_rows=rows,
        l0_macd_metrics_by_idx=metrics,
        macd_rows=macd_rows,
        as_of_root_l0_idx=3,
        snapshot_revision="sha256:invalid-family-code-prefix",
        diagnostic_rows=diagnostics,
    )

    assert observations == []
    assert diagnostics == [
        {
            "source_event_id": "prospective-3b",
            "bsp_family": "first",
            "bsp_code": "3B",
            "side": "buy",
            "status": "BLOCKED",
            "reason": "warning_hypothesis_contract_mismatch",
            "expected_bsp_family": "third",
            "expected_side": "buy",
        }
    ]


def test_area_times_two_and_histogram_rollover_raise_sell_warning() -> None:
    from chan_bsp.online.macd_early_warning import (
        estimate_tail_l0_macd_early_warning,
    )

    tail, rows, metrics, macd_rows = _sell_fixture()
    result = estimate_tail_l0_macd_early_warning(
        tail=tail,
        l0_rows=rows,
        l0_macd_metrics_by_idx=metrics,
        macd_rows=macd_rows,
        side="sell",
        as_of_root_l0_idx=3,
    )

    assert result["status"] == "READY"
    assert result["formula"] == "2 * current_directional_area < reference_directional_area"
    assert result["reference_directional_area"] == 10.0
    assert result["current_directional_area"] == 3.5
    assert result["estimated_total_directional_area"] == 7.0
    assert result["estimated_area_ratio"] == 0.7
    assert result["histogram_peak_rolled_over"] is True
    assert result["current_peak_smaller_than_reference"] is True
    assert result["price_extreme_extended"] is True
    assert result["terminal_leg_state"] == "ACTIVE_CURRENT_PREFIX"
    assert result["revocable"] is True


def test_area_times_two_equality_is_not_an_early_warning() -> None:
    from chan_bsp.online.macd_early_warning import (
        estimate_tail_l0_macd_early_warning,
    )

    tail, rows, metrics, macd_rows = _sell_fixture()
    metrics[3]["positive_area"] = 5.0
    metrics[3]["macd_positive_peak"] = 2.0
    macd_rows[-3]["macd"] = 1.5
    macd_rows[-2]["macd"] = 2.0
    macd_rows[-1]["macd"] = 1.5

    result = estimate_tail_l0_macd_early_warning(
        tail=tail,
        l0_rows=rows,
        l0_macd_metrics_by_idx=metrics,
        macd_rows=macd_rows,
        side="sell",
        as_of_root_l0_idx=3,
    )

    assert result["status"] == "PENDING"
    assert result["reason"] == "estimated_area_not_strictly_smaller"
    assert result["estimated_area_ratio"] == 1.0


def test_new_histogram_peak_on_latest_bar_is_not_an_early_warning() -> None:
    from chan_bsp.online.macd_early_warning import (
        estimate_tail_l0_macd_early_warning,
    )

    tail, rows, metrics, macd_rows = _sell_fixture()
    metrics[3]["positive_area"] = 3.5
    metrics[3]["macd_positive_peak"] = 1.5
    macd_rows[-3]["macd"] = 1.0
    macd_rows[-2]["macd"] = 1.0
    macd_rows[-1]["macd"] = 1.5

    result = estimate_tail_l0_macd_early_warning(
        tail=tail,
        l0_rows=rows,
        l0_macd_metrics_by_idx=metrics,
        macd_rows=macd_rows,
        side="sell",
        as_of_root_l0_idx=3,
    )

    assert result["status"] == "PENDING"
    assert result["reason"] == "current_histogram_peak_has_not_rolled_over"
    assert result["histogram_peak_rolled_over"] is False


def test_warning_requires_exact_opposite_middle_leg_direction() -> None:
    from chan_bsp.online.macd_early_warning import (
        estimate_tail_l0_macd_early_warning,
    )

    tail, rows, metrics, macd_rows = _sell_fixture()
    rows[1]["direction"] = ""
    result = estimate_tail_l0_macd_early_warning(
        tail=tail,
        l0_rows=rows,
        l0_macd_metrics_by_idx=metrics,
        macd_rows=macd_rows,
        side="sell",
        as_of_root_l0_idx=3,
    )

    assert result["status"] == "PENDING"
    assert result["reason"] == "terminal_l0_direction_or_confirmation_mismatch"


def test_warning_is_mirrored_for_negative_histogram_buy() -> None:
    from chan_bsp.online.macd_early_warning import (
        estimate_tail_l0_macd_early_warning,
    )

    fixture = _mirror_buy(*_sell_fixture())
    tail, rows, metrics, macd_rows = fixture
    result = estimate_tail_l0_macd_early_warning(
        tail=tail,
        l0_rows=rows,
        l0_macd_metrics_by_idx=metrics,
        macd_rows=macd_rows,
        side="buy",
        as_of_root_l0_idx=3,
    )

    assert result["status"] == "READY"
    assert result["direction"] == "down"
    assert result["price_extreme_extended"] is True
    assert result["estimated_area_ratio"] == 0.7


def test_warning_rejects_macd_rows_beyond_the_active_segment_cutoff() -> None:
    from chan_bsp.online.macd_early_warning import (
        estimate_tail_l0_macd_early_warning,
    )

    tail, rows, metrics, macd_rows = _sell_fixture()
    macd_rows.append(
        {
            "time": "2026-01-01 09:10:00",
            "macd": 0.5,
            "dif": 1.5,
            "dea": 1.25,
        }
    )

    result = estimate_tail_l0_macd_early_warning(
        tail=tail,
        l0_rows=rows,
        l0_macd_metrics_by_idx=metrics,
        macd_rows=macd_rows,
        side="sell",
        as_of_root_l0_idx=3,
    )

    assert result["status"] == "PENDING"
    assert result["reason"] == "terminal_segment_not_at_current_macd_cutoff"


def test_warning_rejects_reference_metric_not_reproducible_from_same_prefix() -> None:
    from chan_bsp.online.macd_early_warning import (
        estimate_tail_l0_macd_early_warning,
    )

    tail, rows, metrics, macd_rows = _sell_fixture()
    metrics[1]["positive_area"] = 11.0
    result = estimate_tail_l0_macd_early_warning(
        tail=tail,
        l0_rows=rows,
        l0_macd_metrics_by_idx=metrics,
        macd_rows=macd_rows,
        side="sell",
        as_of_root_l0_idx=3,
    )

    assert result["status"] == "BLOCKED"
    assert result["reason"] == "reference_segment_macd_aggregate_mismatch"


def test_warning_builder_exposes_pending_reason_for_real_prefix_audit() -> None:
    from chan_bsp.online.macd_early_warning import (
        build_macd_early_warning_observations,
    )

    tail, rows, metrics, macd_rows = _sell_fixture()
    metrics[3]["positive_area"] = 5.0
    metrics[3]["macd_positive_peak"] = 2.0
    macd_rows[-3]["macd"] = 1.5
    macd_rows[-2]["macd"] = 2.0
    macd_rows[-1]["macd"] = 1.5
    diagnostics: list[dict] = []
    observations = build_macd_early_warning_observations(
        prospective_tail_setups=[
            {
                "event_id": "prospective-1s",
                "event_revision": "sha256:event",
                "symbol": "XAUUSD",
                "base_level": "1M",
                "target_level": "L1",
                "bsp_family": "first",
                "bsp_code": "1S",
                "side": "sell",
                "event_price": 112.0,
                "prospective_tail": tail,
                "revisions": {"bsp_rules_revision": "rules-v1"},
            }
        ],
        l0_rows=rows,
        l0_macd_metrics_by_idx=metrics,
        macd_rows=macd_rows,
        as_of_root_l0_idx=3,
        snapshot_revision="sha256:snapshot",
        diagnostic_rows=diagnostics,
    )

    assert observations == []
    assert diagnostics == [
        {
            "source_event_id": "prospective-1s",
            "bsp_code": "1S",
            "side": "sell",
            "status": "PENDING",
            "reason": "estimated_area_not_strictly_smaller",
            "estimated_area_ratio": 1.0,
            "histogram_peak_rolled_over": True,
            "current_peak_smaller_than_reference": True,
        }
    ]


def _warning_observation(
    *,
    prediction_id: str = "prediction-1",
    prediction_revision: str = "",
) -> dict:
    from chan_bsp.online.macd_early_warning import (
        MACD_EARLY_WARNING_RULES_REVISION,
        macd_early_warning_revision,
    )

    row = {
        "schema_version": "chan_bsp_macd_early_warning_v1",
        "prediction_id": prediction_id,
        "prediction_revision": "",
        "source_hypothesis_id": "setup-1",
        "source_event_id": "event-1",
        "source_event_revision": "sha256:event-1",
        "symbol": "XAUUSD",
        "base_level": "1M",
        "target_level": "L1",
        "locator_level": "L0",
        "bsp_family": "first",
        "bsp_code": "1S",
        "display_code": "1S?",
        "side": "sell",
        "status": "READY",
        "formal_bsp": False,
        "is_prospective": True,
        "research_layer": "macd_area_estimate",
        "can_enter_formal_state_machine": False,
        "can_seed_realtime_first_class_anchor_ledger": False,
        "revocable": True,
        "event_time": "2026-01-01 09:09:00",
        "structure_time": "2026-01-01 09:06:00",
        "event_price": 112.0,
        "marker_root_l0_idx": 3,
        "terminal_leg": {
            "segment_idx": 3,
            "t1": "2026-01-01 09:06:00",
            "t2": "2026-01-01 09:09:00",
            "p1": 104.0,
            "p2": 112.0,
            "root_l0_segment_indices": [3],
        },
        "evidence": {
            "status": "READY",
            "formula": (
                "2 * current_directional_area < "
                "reference_directional_area"
            ),
            "area_multiplier": 2.0,
            "macd_revision": "sha256:current-prefix-only",
            "reference_directional_area": 10.0,
            "current_directional_area": 3.5,
            "estimated_total_directional_area": 7.0,
            "estimated_area_ratio": 0.7,
            "reference_directional_peak": 4.0,
            "current_directional_peak": 1.5,
            "latest_directional_histogram_abs": 1.0,
            "price_extreme_extended": True,
            "histogram_peak_rolled_over": True,
            "current_peak_smaller_than_reference": True,
            "terminal_leg_state": "ACTIVE_CURRENT_PREFIX",
            "is_current_snapshot_tail": True,
            "evidence_complete_at_root_l0_idx": 3,
            "structure_terminal_time": "2026-01-01 09:09:00",
            "current_histogram_peak_time": "2026-01-01 09:08:00",
            "latest_histogram_time": "2026-01-01 09:09:00",
        },
        "actionability": {"status": "LOCAL_AUDIT_EARLY_WARNING"},
        "execution_authorization": {
            "status": "BLOCKED",
            "ea_export_allowed": False,
        },
        "trigger": {"status": "BLOCKED"},
        "delivery": {"status": "BLOCKED"},
        "semantic_mapping": {
            "status": "engineering_only",
            "claims_original_text_equivalence": False,
        },
        "as_of": {
            "root_l0_idx": 3,
            "snapshot_revision": "sha256:snapshot-1",
            "verified": True,
        },
        "revisions": {
            "macd_early_warning_rules_revision": (
                MACD_EARLY_WARNING_RULES_REVISION
            ),
            "snapshot_revision": "sha256:snapshot-1",
            "macd_revision": "sha256:current-prefix-only",
        },
    }
    row["prediction_revision"] = (
        prediction_revision or macd_early_warning_revision(row)
    )
    return row


def _warning_bundle(observations: list[dict]) -> dict:
    return {
        "schema_version": "chan_bsp_events_v1",
        "status": "ok",
        "official_engine": "sidepath_same_level",
        "symbol": "XAUUSD",
        "base_level": "1M",
        "as_of_root_l0_idx": 3,
        "snapshot_revision": "sha256:snapshot-1",
        "input_validation": {"passed": True},
        "macd_early_warning_observations": observations,
    }


def _warning_clock(*, generation: int, close_time: str) -> dict:
    from chan_bsp.online.macd_early_warning import (
        MACD_EARLY_WARNING_RULES_REVISION,
    )

    return {
        "as_of_bar_seq": generation,
        "as_of_bar_close_time": close_time,
        "generation_seq": generation,
        "snapshot_revision": "sha256:snapshot-1",
        "rules_revision": MACD_EARLY_WARNING_RULES_REVISION,
    }


def _third_buy_watch_and_prewatch_setup() -> tuple[
    dict,
    dict,
    list[dict],
    dict[int, dict],
    list[dict],
]:
    tail, rows, metrics, macd_rows = _mirror_buy(*_sell_fixture())
    base_event = {
        "event_id": "prospective-3b",
        "event_revision": "sha256:prospective-3b",
        "symbol": "XAUUSD",
        "base_level": "1M",
        "target_level": "L1",
        "bsp_family": "third",
        "bsp_code": "3B",
        "side": "buy",
        "event_price": rows[-1]["p2"],
        "structure_time": rows[-1]["t1"],
        "event_time": rows[-1]["t2"],
        "prospective_tail": tail,
        "revisions": {"bsp_rules_revision": "rules-v1"},
    }
    watch = deepcopy(base_event)
    watch["watch_stage_eligibility"] = {
        "status": "READY",
        "reason": "",
    }
    prewatch = deepcopy(base_event)
    prewatch["analysis_state"] = prewatch["state"] = "PREWATCH"
    prewatch["watch_stage_eligibility"] = {
        "status": "PREWATCH",
        "reason": "official_l0_movement_not_formed",
    }
    return watch, prewatch, rows, metrics, macd_rows


def test_early_warning_sidecar_never_writes_formal_outbox_or_anchor_ledger(
    tmp_path: Path,
) -> None:
    from chan_bsp.online.macd_early_warning_observer import (
        MacdEarlyWarningObserver,
    )

    state_path = tmp_path / "warning_state.json"
    observer = MacdEarlyWarningObserver(
        symbol="XAUUSD",
        base_level="1M",
        state_path=state_path,
    )
    warmup = observer.observe(
        event_bundle=_warning_bundle([_warning_observation()]),
        clock=_warning_clock(generation=1, close_time="2026-01-01 09:10:00"),
        warmup=True,
    )
    assert warmup["alerts"] == []
    assert warmup["open_predictions"][0]["is_backfilled"] is True

    revoked = observer.observe(
        event_bundle=_warning_bundle([]),
        clock=_warning_clock(generation=2, close_time="2026-01-01 09:11:00"),
    )
    assert revoked["journal"][-1]["to_state"] == "PREDICTION_REVOKED"

    visible = observer.observe(
        event_bundle=_warning_bundle(
            [_warning_observation(prediction_id="prediction-2")]
        ),
        clock=_warning_clock(generation=3, close_time="2026-01-01 09:12:00"),
    )
    assert len(visible["alerts"]) == 1
    assert visible["current_advisory"]["alerted"] is True
    assert "outbox" not in visible
    assert "realtime_first_class_anchor_ledger" not in visible

    restarted = MacdEarlyWarningObserver(
        symbol="XAUUSD",
        base_level="1M",
        state_path=state_path,
    ).snapshot()
    assert restarted["alerts"] == visible["alerts"]
    assert restarted["journal"] == visible["journal"]


def test_prewatch_warning_uses_dedicated_schema_display_and_prediction_namespace() -> None:
    from chan_bsp.online import macd_early_warning as macd_lane

    watch_setup, prewatch_setup, rows, metrics, macd_rows = (
        _third_buy_watch_and_prewatch_setup()
    )
    watch = macd_lane.build_macd_early_warning_observations(
        prospective_tail_setups=[watch_setup],
        l0_rows=rows,
        l0_macd_metrics_by_idx=metrics,
        macd_rows=macd_rows,
        as_of_root_l0_idx=3,
        snapshot_revision="sha256:snapshot-1",
    )[0]
    assert watch["schema_version"] == "chan_bsp_macd_early_warning_v1"
    assert watch["display_code"] == "3B?"

    prewatch = macd_lane.build_macd_prewatch_warning_observations(
        prewatch_tail_setups=[prewatch_setup],
        l0_rows=rows,
        l0_macd_metrics_by_idx=metrics,
        macd_rows=macd_rows,
        as_of_root_l0_idx=3,
        snapshot_revision="sha256:snapshot-1",
    )[0]
    assert prewatch["schema_version"] == (
        "chan_bsp_macd_prewatch_warning_v1"
    )
    assert prewatch["display_code"] == "3B~"
    assert prewatch["source_hypothesis_id"] == watch["source_hypothesis_id"]
    assert prewatch["prediction_id"] != watch["prediction_id"]


def test_prewatch_builder_only_accepts_official_l0_movement_gap() -> None:
    from chan_bsp.online import macd_early_warning as macd_lane

    _watch_setup, prewatch_setup, rows, metrics, macd_rows = (
        _third_buy_watch_and_prewatch_setup()
    )
    wrong_status = deepcopy(prewatch_setup)
    wrong_status["watch_stage_eligibility"] = {
        "status": "READY",
        "reason": "",
    }
    wrong_reason = deepcopy(prewatch_setup)
    wrong_reason["watch_stage_eligibility"] = {
        "status": "PREWATCH",
        "reason": "official_l0_movement_analysis_unavailable",
    }

    assert (
        macd_lane.build_macd_prewatch_warning_observations(
            prewatch_tail_setups=[wrong_status, wrong_reason],
            l0_rows=rows,
            l0_macd_metrics_by_idx=metrics,
            macd_rows=macd_rows,
            as_of_root_l0_idx=3,
            snapshot_revision="sha256:snapshot-1",
        )
        == []
    )
