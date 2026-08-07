from __future__ import annotations

import sys
from copy import deepcopy
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))


def _clock(
    generation: int,
    close_time: str,
    *,
    snapshot_revision: str = "sha256:snapshot-1",
) -> dict:
    from chan_bsp.online.macd_early_warning import (
        MACD_EARLY_WARNING_RULES_REVISION,
    )

    return {
        "as_of_bar_seq": generation,
        "as_of_bar_close_time": close_time,
        "generation_seq": generation,
        "snapshot_revision": snapshot_revision,
        "rules_revision": MACD_EARLY_WARNING_RULES_REVISION,
    }


def _observation(
    *,
    prediction_id: str = "prediction-1",
    snapshot_revision: str = "sha256:snapshot-1",
    latest_histogram_time: str = "2026-01-01 09:09:00",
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
        "warning_type": "macd_area_estimate",
        "formal_bsp": False,
        "is_prospective": True,
        "research_layer": "macd_area_estimate",
        "can_enter_formal_state_machine": False,
        "can_seed_realtime_first_class_anchor_ledger": False,
        "revocable": True,
        "structure_time": "2026-01-01 09:06:00",
        "event_time": "2026-01-01 09:09:00",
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
            "schema_version": "chan_bsp_macd_area_estimate_evidence_v1",
            "status": "READY",
            "formula": (
                "2 * current_directional_area < "
                "reference_directional_area"
            ),
            "area_multiplier": 2.0,
            "direction": "up",
            "terminal_leg_state": "ACTIVE_CURRENT_PREFIX",
            "is_current_snapshot_tail": True,
            "previous_leg_root_l0_indices": [1],
            "terminal_leg_root_l0_indices": [3],
            "evidence_complete_at_root_l0_idx": 3,
            "structure_terminal_time": "2026-01-01 09:09:00",
            "current_histogram_peak_time": "2026-01-01 09:08:00",
            "latest_histogram_time": latest_histogram_time,
            "estimated_area_ratio": 0.7,
            "reference_directional_area": 10.0,
            "current_directional_area": 3.5,
            "estimated_total_directional_area": 7.0,
            "reference_directional_peak": 4.0,
            "current_directional_peak": 1.5,
            "latest_directional_histogram_abs": 1.0,
            "price_extreme_extended": True,
            "histogram_peak_rolled_over": True,
            "current_peak_smaller_than_reference": True,
            "macd_revision": "sha256:current-prefix-only",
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
            "snapshot_revision": snapshot_revision,
            "verified": True,
        },
        "revisions": {
            "macd_early_warning_rules_revision": (
                MACD_EARLY_WARNING_RULES_REVISION
            ),
            "snapshot_revision": snapshot_revision,
            "macd_revision": "sha256:current-prefix-only",
        },
    }
    row["prediction_revision"] = macd_early_warning_revision(row)
    return row


def _bundle(
    observations: list[dict],
    *,
    snapshot_revision: str = "sha256:snapshot-1",
    warning_diagnostics_status: str = "ok",
    prewatch_observations: list[dict] | None = None,
) -> dict:
    payload = {
        "schema_version": "chan_bsp_events_v1",
        "status": "ok",
        "official_engine": "sidepath_same_level",
        "symbol": "XAUUSD",
        "base_level": "1M",
        "as_of_root_l0_idx": 3,
        "snapshot_revision": snapshot_revision,
        "input_validation": {"passed": True},
        "prospective_tail_diagnostics": {"status": "ok"},
        "macd_early_warning_diagnostics": {
            "status": warning_diagnostics_status,
            "reason": (
                ""
                if warning_diagnostics_status == "ok"
                else "macd_early_warning_failed: synthetic gap"
            ),
        },
        "macd_early_warning_observations": observations,
    }
    if prewatch_observations is not None:
        payload["macd_prewatch_warning_diagnostics"] = {
            "status": "ok",
            "reason": "",
        }
        payload["macd_prewatch_warning_observations"] = prewatch_observations
    return payload


def _formal_online_state(
    generation: int,
    close_time: str,
    *,
    observation_status: str,
    snapshot_revision: str = "sha256:snapshot-1",
) -> dict:
    return {
        "observation_status": observation_status,
        "observation_reason": "",
        "last_clock": {
            **_clock(
                generation,
                close_time,
                snapshot_revision=snapshot_revision,
            ),
            "rules_revision": "formal-bsp-rules-revision",
        },
    }


def test_observer_rejects_nested_macd_time_after_closed_bar_cutoff(
    tmp_path: Path,
) -> None:
    """A valid self-hash must not authorize future nested MACD evidence."""
    from chan_bsp.online.macd_early_warning_observer import (
        MacdEarlyWarningObserver,
    )

    observer = MacdEarlyWarningObserver(
        symbol="XAUUSD",
        base_level="1M",
        state_path=tmp_path / "warning_state.json",
    )
    future = _observation(
        latest_histogram_time="2026-01-01 12:00:00",
    )

    with pytest.raises(
        ValueError,
        match="(future|exceeds cutoff).*latest_histogram_time",
    ):
        observer.observe(
            event_bundle=_bundle([future]),
            clock=_clock(1, "2026-01-01 09:10:00"),
            warmup=True,
        )


def test_observer_rejects_self_hashed_warning_with_invalid_area_formula(
    tmp_path: Path,
) -> None:
    from chan_bsp.online.macd_early_warning import (
        macd_early_warning_revision,
    )
    from chan_bsp.online.macd_early_warning_observer import (
        MacdEarlyWarningObserver,
    )

    invalid = _observation()
    invalid["evidence"]["estimated_area_ratio"] = 1.1
    invalid["prediction_revision"] = macd_early_warning_revision(invalid)
    observer = MacdEarlyWarningObserver(
        symbol="XAUUSD",
        base_level="1M",
        state_path=tmp_path / "warning_state.json",
    )

    with pytest.raises(ValueError, match="area.*contract"):
        observer.observe(
            event_bundle=_bundle([invalid]),
            clock=_clock(1, "2026-01-01 09:10:00"),
            warmup=True,
        )


def test_warning_diagnostics_gap_creates_barrier_and_recovery_is_warmup(
    tmp_path: Path,
) -> None:
    """An unavailable lane is an unknown prefix, not a causal empty set."""
    from mt5_sync_support.higher_level import (
        _observe_macd_early_warning_prefix,
    )

    state_path = tmp_path / "warning_state.json"
    _observe_macd_early_warning_prefix(
        event_bundle=_bundle([]),
        symbol="XAUUSD",
        base_level="1M",
        state_path=state_path,
        formal_online_state=_formal_online_state(
            1,
            "2026-01-01 09:10:00",
            observation_status="warmup",
        ),
    )
    visible = _observe_macd_early_warning_prefix(
        event_bundle=_bundle([_observation()]),
        symbol="XAUUSD",
        base_level="1M",
        state_path=state_path,
        formal_online_state=_formal_online_state(
            2,
            "2026-01-01 09:11:00",
            observation_status="observed",
        ),
    )
    assert len(visible["alerts"]) == 1

    blocked = _observe_macd_early_warning_prefix(
        event_bundle=_bundle([], warning_diagnostics_status="unavailable"),
        symbol="XAUUSD",
        base_level="1M",
        state_path=state_path,
        formal_online_state=_formal_online_state(
            3,
            "2026-01-01 09:12:00",
            observation_status="observed",
        ),
    )
    recovered = _observe_macd_early_warning_prefix(
        event_bundle=_bundle(
            [_observation(prediction_id="prediction-first-seen-in-gap")]
        ),
        symbol="XAUUSD",
        base_level="1M",
        state_path=state_path,
        formal_online_state=_formal_online_state(
            4,
            "2026-01-01 09:13:00",
            observation_status="observed",
        ),
    )

    assert blocked["observation_status"] == "blocked"
    assert blocked["pending_blocked_gap_recovery"] is True
    assert blocked["blocked_observations"][-1]["barrier_active"] is True
    assert recovered["observation_status"] == "blocked_gap_recovery_warmup"
    assert len(recovered["alerts"]) == 1
    assert recovered["current_advisory"]["alerted"] is False
    assert recovered["open_predictions"][0]["is_backfilled"] is True


def test_warning_builds_blocked_clock_from_closed_kline_when_formal_clock_fails(
    tmp_path: Path,
) -> None:
    from mt5_sync_support.higher_level import (
        _observe_macd_early_warning_prefix,
    )

    state_path = tmp_path / "warning_state.json"
    _observe_macd_early_warning_prefix(
        event_bundle=_bundle([]),
        symbol="XAUUSD",
        base_level="1M",
        state_path=state_path,
        formal_online_state=_formal_online_state(
            1,
            "2026-01-01 09:10:00",
            observation_status="warmup",
        ),
    )
    _observe_macd_early_warning_prefix(
        event_bundle=_bundle([_observation()]),
        symbol="XAUUSD",
        base_level="1M",
        state_path=state_path,
        formal_online_state=_formal_online_state(
            2,
            "2026-01-01 09:11:00",
            observation_status="observed",
        ),
    )
    unavailable = {
        **_bundle([]),
        "status": "unavailable",
        "reason": "formal_observer_failed",
        "snapshot_revision": "sha256:blocked",
    }
    blocked = _observe_macd_early_warning_prefix(
        event_bundle=unavailable,
        symbol="XAUUSD",
        base_level="1M",
        state_path=state_path,
        formal_online_state={
            "observation_status": "blocked",
            "observation_reason": "formal_observer_failed",
            "last_clock": {},
        },
        klines=[{"time": "2026-01-01 09:12:00"}],
    )

    assert blocked["observation_status"] == "blocked"
    assert blocked["last_clock"]["as_of_bar_close_time"] == (
        "2026-01-01 09:13:00"
    )
    assert blocked["pending_blocked_gap_recovery"] is True
    assert blocked["open_predictions"] == []
    assert blocked["journal"][-1]["to_state"] == "PREDICTION_REVOKED"


def _warning_builder_prefixes() -> tuple[dict, dict]:
    from chan_bsp.online.macd_early_warning import (
        build_macd_early_warning_observations,
    )

    tail = {
        "direction": "up",
        "t1": "2026-01-01 09:00:00",
        "t2": "2026-01-01 09:09:00",
        "root_l0_segment_indices": [1, 2, 3],
    }
    rows = [
        {
            "idx": 1,
            "direction": "up",
            "p1": 100.0,
            "p2": 110.0,
            "low": 100.0,
            "high": 110.0,
            "t1": "2026-01-01 09:00:00",
            "t2": "2026-01-01 09:03:00",
            "is_sure": True,
            "source_root_l0_segment_indices": [1],
        },
        {
            "idx": 2,
            "direction": "down",
            "p1": 110.0,
            "p2": 104.0,
            "low": 104.0,
            "high": 110.0,
            "t1": "2026-01-01 09:03:00",
            "t2": "2026-01-01 09:06:00",
            "is_sure": True,
            "source_root_l0_segment_indices": [2],
        },
        {
            "idx": 3,
            "direction": "up",
            "p1": 104.0,
            "p2": 112.0,
            "low": 104.0,
            "high": 112.0,
            "t1": "2026-01-01 09:06:00",
            "t2": "2026-01-01 09:09:00",
            "is_sure": False,
            "source_root_l0_segment_indices": [3],
        },
    ]
    metrics = {
        1: {
            "positive_area": 12.0,
            "macd_positive_peak": 4.0,
            "dif_high": 5.0,
            "dea_high": 4.0,
            "bar_count": 3,
            "segment_idx": 1,
            "segment_t1": "2026-01-01 09:00:00",
            "segment_t2": "2026-01-01 09:03:00",
            "source_root_l0_segment_indices": [1],
            "macd_revision": "sha256:prefix-1",
        },
        3: {
            "positive_area": 3.5,
            "macd_positive_peak": 1.5,
            "dif_high": 2.0,
            "dea_high": 1.0,
            "bar_count": 3,
            "segment_idx": 3,
            "segment_t1": "2026-01-01 09:06:00",
            "segment_t2": "2026-01-01 09:09:00",
            "source_root_l0_segment_indices": [3],
            "macd_revision": "sha256:prefix-1",
        },
    }
    macd_rows = [
        {
            "time": "2026-01-01 09:01:00",
            "macd": 4.0,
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
            "macd": 4.0,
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
    event = {
        "event_id": "event-1",
        "event_revision": "sha256:event-prefix-1",
        "symbol": "XAUUSD",
        "base_level": "1M",
        "target_level": "L1",
        "bsp_family": "first",
        "bsp_code": "1S",
        "side": "sell",
        "event_price": 112.0,
        "prospective_tail": tail,
        "structural_candidate": {
            "reference_center_context_fingerprint": "context-1",
        },
        "revisions": {"bsp_rules_revision": "rules-1"},
    }
    first = build_macd_early_warning_observations(
        prospective_tail_setups=[event],
        l0_rows=rows,
        l0_macd_metrics_by_idx=metrics,
        macd_rows=macd_rows,
        as_of_root_l0_idx=3,
        snapshot_revision="sha256:snapshot-1",
    )[0]

    rows_2 = deepcopy(rows)
    rows_2[-1].update(
        {
            "p2": 113.0,
            "high": 113.0,
            "t2": "2026-01-01 09:11:00",
        }
    )
    metrics_2 = deepcopy(metrics)
    metrics_2[1]["macd_revision"] = "sha256:prefix-2"
    metrics_2[3].update(
        {
            "positive_area": 5.5,
            "macd_positive_peak": 1.7,
            "bar_count": 5,
            "segment_t2": "2026-01-01 09:11:00",
            "macd_revision": "sha256:prefix-2",
        }
    )
    macd_rows_2 = [
        *macd_rows,
        {
            "time": "2026-01-01 09:10:00",
            "macd": 1.7,
            "dif": 2.1,
            "dea": 1.5,
        },
        {
            "time": "2026-01-01 09:11:00",
            "macd": 0.3,
            "dif": 1.9,
            "dea": 1.6,
        },
    ]
    event_2 = deepcopy(event)
    event_2["event_revision"] = "sha256:event-prefix-2"
    event_2["event_price"] = 113.0
    event_2["prospective_tail"]["t2"] = "2026-01-01 09:11:00"
    second = build_macd_early_warning_observations(
        prospective_tail_setups=[event_2],
        l0_rows=rows_2,
        l0_macd_metrics_by_idx=metrics_2,
        macd_rows=macd_rows_2,
        as_of_root_l0_idx=3,
        snapshot_revision="sha256:snapshot-2",
    )[0]
    return first, second


def _third_buy_fixture() -> tuple[list[dict], dict[int, dict], list[dict]]:
    rows = [
        {
            "idx": 1,
            "direction": "down",
            "p1": 120.0,
            "p2": 110.0,
            "low": 110.0,
            "high": 120.0,
            "t1": "2026-01-01 09:00:00",
            "t2": "2026-01-01 09:03:00",
            "is_sure": True,
            "source_root_l0_segment_indices": [1],
        },
        {
            "idx": 2,
            "direction": "up",
            "p1": 110.0,
            "p2": 116.0,
            "low": 110.0,
            "high": 116.0,
            "t1": "2026-01-01 09:03:00",
            "t2": "2026-01-01 09:06:00",
            "is_sure": True,
            "source_root_l0_segment_indices": [2],
        },
        {
            "idx": 3,
            "direction": "down",
            "p1": 116.0,
            "p2": 108.0,
            "low": 108.0,
            "high": 116.0,
            "t1": "2026-01-01 09:06:00",
            "t2": "2026-01-01 09:09:00",
            "is_sure": False,
            "source_root_l0_segment_indices": [3],
        },
    ]
    metrics = {
        1: {
            "negative_area": 10.0,
            "macd_negative_peak_abs": 4.0,
            "dif_low": -5.0,
            "dea_low": -4.0,
            "bar_count": 3,
            "segment_idx": 1,
            "segment_t1": rows[0]["t1"],
            "segment_t2": rows[0]["t2"],
            "source_root_l0_segment_indices": [1],
            "macd_revision": "sha256:current-prefix-only",
        },
        3: {
            "negative_area": 3.5,
            "macd_negative_peak_abs": 1.5,
            "dif_low": -2.0,
            "dea_low": -1.0,
            "bar_count": 3,
            "segment_idx": 3,
            "segment_t1": rows[2]["t1"],
            "segment_t2": rows[2]["t2"],
            "source_root_l0_segment_indices": [3],
            "macd_revision": "sha256:current-prefix-only",
        },
    }
    macd_rows = [
        {
            "time": "2026-01-01 09:01:00",
            "macd": -3.0,
            "dif": -4.0,
            "dea": -2.5,
        },
        {
            "time": "2026-01-01 09:02:00",
            "macd": -4.0,
            "dif": -5.0,
            "dea": -3.0,
        },
        {
            "time": "2026-01-01 09:03:00",
            "macd": -3.0,
            "dif": -4.5,
            "dea": -3.0,
        },
        {
            "time": "2026-01-01 09:07:00",
            "macd": -1.0,
            "dif": -1.5,
            "dea": -1.0,
        },
        {
            "time": "2026-01-01 09:08:00",
            "macd": -1.5,
            "dif": -2.0,
            "dea": -1.25,
        },
        {
            "time": "2026-01-01 09:09:00",
            "macd": -1.0,
            "dif": -1.8,
            "dea": -1.3,
        },
    ]
    return rows, metrics, macd_rows


def _build_third_buy_watch_and_prewatch_observations() -> tuple[dict, dict]:
    from chan_bsp.online import macd_early_warning as macd_lane

    rows, metrics, macd_rows = _third_buy_fixture()
    tail = {
        "direction": "down",
        "t1": rows[0]["t1"],
        "t2": rows[-1]["t2"],
        "root_l0_segment_indices": [1, 2, 3],
    }
    base_event = {
        "event_id": "third-buy",
        "event_revision": "sha256:third-buy",
        "symbol": "XAUUSD",
        "base_level": "1M",
        "target_level": "L1",
        "bsp_family": "third",
        "bsp_code": "3B",
        "side": "buy",
        "event_price": 108.0,
        "structure_time": rows[-1]["t1"],
        "event_time": rows[-1]["t2"],
        "prospective_tail": tail,
        "revisions": {"bsp_rules_revision": "rules-v1"},
    }
    watch = macd_lane.build_macd_early_warning_observations(
        prospective_tail_setups=[base_event],
        l0_rows=rows,
        l0_macd_metrics_by_idx=metrics,
        macd_rows=macd_rows,
        as_of_root_l0_idx=3,
        snapshot_revision="sha256:snapshot-1",
    )[0]
    prewatch_event = {
        **deepcopy(base_event),
        "analysis_state": "PREWATCH",
        "state": "PREWATCH",
        "watch_stage_eligibility": {
            "status": "PREWATCH",
            "reason": "official_l0_movement_not_formed",
        },
    }
    prewatch = macd_lane.build_macd_prewatch_warning_observations(
        prewatch_tail_setups=[prewatch_event],
        l0_rows=rows,
        l0_macd_metrics_by_idx=metrics,
        macd_rows=macd_rows,
        as_of_root_l0_idx=3,
        snapshot_revision="sha256:snapshot-1",
    )[0]
    return watch, prewatch


def test_peak_time_revision_keeps_prediction_id_and_does_not_duplicate_alert(
    tmp_path: Path,
) -> None:
    """Mutable C-leg peak evidence belongs to revision, not prediction identity."""
    from chan_bsp.online.macd_early_warning_observer import (
        MacdEarlyWarningObserver,
    )

    first, second = _warning_builder_prefixes()
    assert first["source_hypothesis_id"] == second["source_hypothesis_id"]
    assert (
        first["evidence"]["current_histogram_peak_time"]
        != second["evidence"]["current_histogram_peak_time"]
    )
    assert first["prediction_id"] == second["prediction_id"]

    observer = MacdEarlyWarningObserver(
        symbol="XAUUSD",
        base_level="1M",
        state_path=tmp_path / "warning_state.json",
    )
    observer.observe(
        event_bundle=_bundle([]),
        clock=_clock(1, "2026-01-01 09:08:00"),
        warmup=True,
    )
    observer.observe(
        event_bundle=_bundle([first]),
        clock=_clock(2, "2026-01-01 09:10:00"),
    )
    state = observer.observe(
        event_bundle=_bundle(
            [second],
            snapshot_revision="sha256:snapshot-2",
        ),
        clock=_clock(
            3,
            "2026-01-01 09:12:00",
            snapshot_revision="sha256:snapshot-2",
        ),
    )

    assert len(state["alerts"]) == 1
    assert len(state["open_predictions"]) == 1
    assert len(state["open_predictions"][0]["revision_history"]) == 2


def test_revoked_same_prediction_reopens_as_new_episode(
    tmp_path: Path,
) -> None:
    """Policy: stable prediction ID, distinct idempotent alert per reappearance."""
    from chan_bsp.online.macd_early_warning_observer import (
        MacdEarlyWarningObserver,
    )

    observation = _observation()
    observer = MacdEarlyWarningObserver(
        symbol="XAUUSD",
        base_level="1M",
        state_path=tmp_path / "warning_state.json",
    )
    observer.observe(
        event_bundle=_bundle([]),
        clock=_clock(1, "2026-01-01 09:08:00"),
        warmup=True,
    )
    first_visible = observer.observe(
        event_bundle=_bundle([observation]),
        clock=_clock(2, "2026-01-01 09:10:00"),
    )
    assert len(first_visible["alerts"]) == 1
    revoked = observer.observe(
        event_bundle=_bundle([]),
        clock=_clock(3, "2026-01-01 09:11:00"),
    )
    assert revoked["open_predictions"] == []

    reopened = observer.observe(
        event_bundle=_bundle([observation]),
        clock=_clock(4, "2026-01-01 09:12:00"),
    )

    assert [row["prediction_id"] for row in reopened["open_predictions"]] == [
        observation["prediction_id"]
    ]
    assert reopened["open_predictions"][0]["episode_seq"] == 2
    assert len(reopened["alerts"]) == 2
    assert [row["episode_seq"] for row in reopened["alerts"]] == [1, 2]
    assert len({row["alert_id"] for row in reopened["alerts"]}) == 2
    assert reopened["journal"][-1]["to_state"] == "PREDICTION_VISIBLE"
    assert reopened["journal"][-1]["episode_seq"] == 2
    assert reopened["journal"][-1]["reason"] == "macd_area_estimate_reappeared"


def test_prewatch_observer_uses_independent_state_and_graduates_into_watch(
    tmp_path: Path,
) -> None:
    from chan_bsp.online.macd_early_warning import (
        MACD_PREWATCH_WARNING_RULES_REVISION,
    )
    from chan_bsp.online.macd_early_warning_observer import (
        MacdEarlyWarningObserver,
        MacdPrewatchWarningObserver,
    )

    def prewatch_clock(generation: int, close_time: str) -> dict:
        return {
            **_clock(generation, close_time),
            "rules_revision": MACD_PREWATCH_WARNING_RULES_REVISION,
        }

    watch, prewatch = _build_third_buy_watch_and_prewatch_observations()
    assert watch["source_hypothesis_id"] == prewatch["source_hypothesis_id"]
    assert watch["prediction_id"] != prewatch["prediction_id"]

    prewatch_observer = MacdPrewatchWarningObserver(
        symbol="XAUUSD",
        base_level="1M",
        state_path=tmp_path / "prewatch_state.json",
    )
    warmup = prewatch_observer.observe(
        event_bundle=_bundle(
            [],
            prewatch_observations=[],
        ),
        clock=prewatch_clock(1, "2026-01-01 09:10:00"),
        warmup=True,
    )
    assert warmup["alerts"] == []

    visible_prewatch = prewatch_observer.observe(
        event_bundle=_bundle(
            [],
            prewatch_observations=[prewatch],
        ),
        clock=prewatch_clock(2, "2026-01-01 09:11:00"),
    )
    assert visible_prewatch["schema_version"] != (
        "chan_bsp_macd_early_warning_state_v1"
    )
    assert len(visible_prewatch["alerts"]) == 1

    watch_observer = MacdEarlyWarningObserver(
        symbol="XAUUSD",
        base_level="1M",
        state_path=tmp_path / "watch_state.json",
    )
    watch_observer.observe(
        event_bundle=_bundle([]),
        clock=_clock(1, "2026-01-01 09:10:00"),
        warmup=True,
    )
    watch_visible = watch_observer.observe(
        event_bundle=_bundle([watch]),
        clock=_clock(2, "2026-01-01 09:11:00"),
    )
    assert len(watch_visible["alerts"]) == 1
    assert visible_prewatch["alerts"][0]["alert_id"] != (
        watch_visible["alerts"][0]["alert_id"]
    )

    graduated = prewatch_observer.observe(
        event_bundle=_bundle([watch], prewatch_observations=[]),
        clock=prewatch_clock(3, "2026-01-01 09:12:00"),
    )

    assert graduated["journal"][-1]["to_state"] == "PREDICTION_REVOKED"
    assert graduated["journal"][-1]["reason"] == "graduated_to_watch_stage"
    assert "outbox" not in graduated
    assert "realtime_first_class_anchor_ledger" not in graduated
