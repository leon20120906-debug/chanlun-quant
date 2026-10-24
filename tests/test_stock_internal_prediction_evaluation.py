from __future__ import annotations

from pathlib import Path

from a_share_scanner.prediction_evaluation import (
    EvaluationConfig,
    cache_prefix_sha256,
    evaluate_prediction_steps,
)
from chan_recursive_engine.a_share.kline_cache import write_cached_klines


def _row(time: str, *, opened: float, high: float, low: float, close: float) -> dict:
    return {"time": time, "closed_at": time, "open": opened, "high": high,
            "low": low, "close": close, "volume": 1000.0, "symbol": "sh.600000"}


def _cache(tmp_path: Path, rows: list[dict]) -> Path:
    root = tmp_path / "cache"
    write_cached_klines(root, "sh.600000", rows, base_level="5M",
                        bar_time_semantics="end")
    return root


def _event(rows: list[dict], *, confirmed: bool = False) -> dict:
    return {
        "event_id": "moving-id-does-not-define-sample",
        "native_origin": {"begin_bar_idx": 0, "t1": rows[0]["time"], "p1": 11.0},
        "event_time": rows[0]["time"], "event_price": 9.2,
        "candidate_low": 9.0, "first_seen_market_time": rows[0]["time"],
        "first_seen_at": "processed-1",
        "native_segment_end": {"confirmed": confirmed},
    }


def test_repeated_prefixes_are_one_episode_and_probability_stays_unknown(tmp_path):
    rows = [
        _row("2026-07-01 09:35:00", opened=9.4, high=9.6, low=9.2, close=9.4),
        _row("2026-07-01 09:40:00", opened=10.0, high=10.2, low=9.8, close=10.1),
        _row("2026-07-02 09:35:00", opened=10.2, high=12.1, low=9.5, close=11.8),
    ]
    root = _cache(tmp_path, rows)
    first = _event(rows)
    later = {**first, "event_id": "renumbered", "native_segment_end": {
        "confirmed": True, "knowledge_time": rows[2]["time"], "knowledge_bar_idx": 2}}
    result = evaluate_prediction_steps([
        {"symbol": "sh.600000", "prefix_rows": 1, "market_cutoff": rows[0]["time"],
         "actually_processed_at": "processed-1", "prediction_candidates": [first],
         "cache_prefix_sha256": cache_prefix_sha256(rows, 1),
         "contract_passed": True},
        {"symbol": "sh.600000", "prefix_rows": 3, "market_cutoff": rows[2]["time"],
         "actually_processed_at": "processed-2", "prediction_candidates": [],
         "prediction_followups": [later],
         "cache_prefix_sha256": cache_prefix_sha256(rows, 3),
         "contract_passed": True},
    ], cache_root=root)

    assert result["independent_episode_count"] == 1
    episode = result["episodes"][0]
    assert episode["repeated_prefix_observations"] == 2
    assert episode["ohlc_price_path_scenario"]["outcome"] == "WIN"
    assert episode["ohlc_price_path_scenario"]["exit_reason"] == "TARGET_2R"
    assert episode["ohlc_price_path_scenario"]["costs"]["quantity_shares"] == 1000
    assert isinstance(episode["ohlc_price_path_scenario"]["costs"]["quantity_shares"], int)
    assert episode["observed_native_confirmation"]["value"] is True
    assert episode["native_end_success"]["value"] is None
    assert episode["native_end_success"]["outcome"] == "CURRENT_NATIVE_CONFIRMATION_OBSERVED_DURABILITY_UNKNOWN"
    assert episode["actual_trade_status"] == "UNKNOWN"
    assert result["descriptive_scenario_statistics"]["observed_win_rate_raw"] is None
    assert result["success_rate"] == {
        "status": "UNKNOWN", "value": None,
        "reasons": ["TARGETED_SELECTION_IS_NOT_REPRESENTATIVE",
                    "COMPLETED_INDEPENDENT_EPISODES_BELOW_MINIMUM_30",
                    "ACTUAL_TRADE_EXECUTION_IS_UNKNOWN"],
    }
    assert result["cost_config"]["status"] == "ASSUMPTION_SCENARIO_ONLY"


def test_t1_same_bar_conflict_uses_conservative_stop_and_gap_open(tmp_path):
    rows = [
        _row("2026-07-01 09:35:00", opened=9.4, high=9.6, low=9.2, close=9.4),
        _row("2026-07-01 09:40:00", opened=10.0, high=12.5, low=8.0, close=11.0),
        # Entry-day target/stop excursions above are ignored by T+1.
        _row("2026-07-02 09:35:00", opened=8.5, high=12.5, low=8.4, close=9.0),
    ]
    root = _cache(tmp_path, rows)
    event = _event(rows)
    result = evaluate_prediction_steps([
        {"symbol": "sh.600000", "prefix_rows": 1, "market_cutoff": rows[0]["time"],
         "actually_processed_at": "processed-1", "prediction_candidates": [event],
         "contract_passed": True},
    ], cache_root=root)
    scenario = result["episodes"][0]["ohlc_price_path_scenario"]
    assert scenario["outcome"] == "LOSS"
    assert scenario["exit_reason"] == "STOP_GAP"
    assert scenario["exit_price"] == 8.5
    assert scenario["costs"]["total_cost_cash"] > 0
    assert scenario["costs"]["net_scenario_return"] < scenario["costs"]["gross_return"]
    assert result["payoff_ratio"]["status"] == "UNKNOWN"
    assert result["descriptive_scenario_statistics"]["observed_payoff_ratio_raw"] is None


def test_one_price_entry_does_not_assume_fill_or_actual_trade(tmp_path):
    rows = [
        _row("2026-07-01 09:35:00", opened=9.4, high=9.6, low=9.2, close=9.4),
        _row("2026-07-01 09:40:00", opened=10.0, high=10.0, low=10.0, close=10.0),
        _row("2026-07-02 09:35:00", opened=10.2, high=12.2, low=9.8, close=11.9),
    ]
    rows[1]["volume"] = 0.0
    root = _cache(tmp_path, rows)
    event = _event(rows)
    result = evaluate_prediction_steps([
        {"symbol": "sh.600000", "prefix_rows": 1, "market_cutoff": rows[0]["time"],
         "actually_processed_at": "processed-1", "prediction_candidates": [event],
         "contract_passed": True},
    ], cache_root=root, config=EvaluationConfig(min_completed_independent_episodes=1))
    episode = result["episodes"][0]
    assert episode["ohlc_price_path_scenario"]["outcome"] == "SUSPENDED_NO_FILL"
    assert episode["actual_trade_status"] == "UNKNOWN"
    assert result["descriptive_scenario_statistics"]["completed_win_loss_count"] == 0
    # Even a low display threshold cannot turn a directed engineering sample
    # with unknown execution into an empirical probability.
    assert result["success_rate"]["status"] == "UNKNOWN"
    assert "TARGETED_SELECTION_IS_NOT_REPRESENTATIVE" in result["success_rate"]["reasons"]


def test_candidate_end_is_separate_from_native_withdrawal_and_stale_false(tmp_path):
    rows = [
        _row("2026-07-01 09:35:00", opened=9.4, high=9.6, low=9.2, close=9.4),
        _row("2026-07-01 09:40:00", opened=10.0, high=10.2, low=9.8, close=10.1),
        _row("2026-07-02 09:35:00", opened=10.2, high=12.1, low=9.5, close=11.8),
        _row("2026-07-02 09:40:00", opened=11.8, high=11.9, low=11.5, close=11.7),
        _row("2026-07-02 09:45:00", opened=11.7, high=11.8, low=11.5, close=11.6),
    ]
    root = _cache(tmp_path, rows)
    first = _event(rows)
    confirmed = {**first, "native_segment_end": {
        "confirmed": True, "knowledge_time": rows[2]["time"], "knowledge_bar_idx": 2}}
    candidate_withdrawn_but_native_current = {
        **first, "state": "WITHDRAWN", "native_segment_end": {
            "confirmed": True, "knowledge_time": rows[3]["time"], "knowledge_bar_idx": 3}}
    stale_false_from_ended_record = {
        **first, "state": "WITHDRAWN", "native_segment_end": {
            "confirmed": False, "observed_at": "processed-3"}}
    result = evaluate_prediction_steps([
        {"symbol": "sh.600000", "prefix_rows": 1, "market_cutoff": rows[0]["time"],
         "actually_processed_at": "processed-1", "prediction_candidates": [first],
         "cache_prefix_sha256": cache_prefix_sha256(rows, 1), "contract_passed": True},
        {"symbol": "sh.600000", "prefix_rows": 3, "market_cutoff": rows[2]["time"],
         "actually_processed_at": "processed-2", "prediction_candidates": [],
         "prediction_followups": [confirmed],
         "cache_prefix_sha256": cache_prefix_sha256(rows, 3), "contract_passed": True},
        {"symbol": "sh.600000", "prefix_rows": 4, "market_cutoff": rows[3]["time"],
         "actually_processed_at": "processed-3", "prediction_candidates": [],
         "prediction_followups": [candidate_withdrawn_but_native_current],
         "cache_prefix_sha256": cache_prefix_sha256(rows, 4), "contract_passed": True},
        {"symbol": "sh.600000", "prefix_rows": 5, "market_cutoff": rows[4]["time"],
         "actually_processed_at": "processed-4", "prediction_candidates": [],
         "prediction_followups": [stale_false_from_ended_record],
         "cache_prefix_sha256": cache_prefix_sha256(rows, 5), "contract_passed": True},
    ], cache_root=root)
    episode = result["episodes"][0]
    assert episode["candidate_episode_end"]["state"] == "WITHDRAWN"
    assert episode["observed_native_confirmation"]["later_withdrawal_observed"] is False
    assert episode["native_end_success"]["outcome"] == "CURRENT_NATIVE_CONFIRMATION_OBSERVED_DURABILITY_UNKNOWN"
    assert episode["native_end_success"]["value"] is None

    broken = evaluate_prediction_steps([
        {"symbol": "sh.600000", "prefix_rows": 1, "market_cutoff": rows[0]["time"],
         "actually_processed_at": "processed-1", "prediction_candidates": [first],
         "cache_prefix_sha256": "sha256:wrong", "contract_passed": True},
    ], cache_root=root)
    assert broken["episodes"][0]["causal_eligibility"] == "REJECTED"
    assert "cache_prefix_sha256_mismatch" in broken["episodes"][0]["causal_rejection_reasons"]


def test_fixed_48_t1_and_incomplete_fifth_session_guards(tmp_path):
    for config in (EvaluationConfig(max_candidate_age_bars=49),
                   EvaluationConfig(max_holding_trade_days=1),
                   EvaluationConfig(max_holding_trade_days=2.5)):
        try:
            config.validate()
        except ValueError:
            pass
        else:
            raise AssertionError("invalid hard-rule configuration was accepted")

    rows = [
        _row("2026-07-01 09:35:00", opened=9.4, high=9.6, low=9.2, close=9.4),
        _row("2026-07-01 09:40:00", opened=10.0, high=10.2, low=9.8, close=10.0),
        _row("2026-07-02 09:35:00", opened=10.0, high=10.2, low=9.8, close=10.0),
        _row("2026-07-03 09:35:00", opened=10.0, high=10.2, low=9.8, close=10.0),
        _row("2026-07-06 09:35:00", opened=10.0, high=10.2, low=9.8, close=10.0),
        _row("2026-07-07 14:55:00", opened=10.0, high=10.2, low=9.8, close=10.0),
    ]
    root = _cache(tmp_path, rows)
    result = evaluate_prediction_steps([
        {"symbol": "sh.600000", "prefix_rows": 1, "market_cutoff": rows[0]["time"],
         "actually_processed_at": "processed-1", "prediction_candidates": [_event(rows)],
         "contract_passed": True},
    ], cache_root=root)
    scenario = result["episodes"][0]["ohlc_price_path_scenario"]
    assert scenario["outcome"] == "CENSORED_HORIZON"
    assert scenario["reason"] == "fifth_session_is_not_proven_closed_at_15_00"
