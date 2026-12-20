from __future__ import annotations

import json
import sys
import time
from datetime import datetime
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from _paths import add_project_paths  # noqa: E402

add_project_paths()

from a_share_scanner import scanner  # noqa: E402
from a_share_scanner.report import write_daily_reports  # noqa: E402
from chan_recursive_engine.a_share.universe import (  # noqa: E402
    infer_board,
    normalize_cn_symbol,
)
from chan_recursive_engine.io.data_sources import TdxTransportError  # noqa: E402


def _event(
    *,
    event_id: str,
    bsp_code: str,
    side: str,
    event_time: str,
    state: str,
    prospective: bool = False,
) -> dict:
    triggered = state == "TRIGGERED"
    return {
        "schema_version": (
            "chan_bsp_prospective_setup_v1"
            if prospective
            else "chan_bsp_event_v1"
        ),
        "event_id": event_id,
        "event_revision": f"revision-{event_id}",
        "symbol": "SH.600000",
        "base_level": "5M",
        "target_level": "L1",
        "bsp_family": {"1": "first", "2": "second", "3": "third"}[bsp_code[0]],
        "bsp_type": bsp_code,
        "bsp_code": bsp_code,
        "side": side,
        "analysis_state": state,
        "state": state,
        "event_time": event_time,
        "event_price": 10.25,
        "formal_bsp": not prospective,
        "is_prospective": prospective,
        "analysis_lane": "current_growth" if prospective else "current_confirmed",
        "watch_stage_eligibility": (
            {
                "status": "READY",
                "basis": "official_l0_movement_center_inside_tail",
            }
            if prospective
            else {}
        ),
        "readiness": {
            "status": "PROVISIONAL_L0_READY"
            if prospective
            else state
        },
        "trigger": {
            "status": "TRIGGERED" if triggered else "PENDING",
            "triggered_at": event_time if triggered else "",
        },
        "freshness": {"fresh": triggered, "age_minutes": 5},
        "actionability": {
            "status": "LOCAL_AUDIT_ONLY" if triggered else "PENDING"
        },
        "invalidation": {"price": 9.8, "rule": "fixture"},
        "revisions": {"bsp_rules_revision": "fixture-rules"},
    }


def test_current_shenzhen_302_prefix_is_kept_in_the_scan_universe() -> None:
    assert normalize_cn_symbol("sz.302132") == "sz.302132"
    assert normalize_cn_symbol("302132") == "sz.302132"
    assert infer_board("sz.302132") == "创业板"


def test_extract_daily_candidates_keeps_official_buy_and_sell_evidence() -> None:
    payload = {
        "status": "ok",
        "official_engine": "sidepath_same_level",
        "events": [
            _event(
                event_id="buy-today",
                bsp_code="1B",
                side="buy",
                event_time="2026-07-30 14:55:00",
                state="TRIGGERED",
            ),
            _event(
                event_id="old-sell",
                bsp_code="3S",
                side="sell",
                event_time="2026-07-29 14:55:00",
                state="NESTING_CONFIRMED",
            ),
            _event(
                event_id="unconfirmed",
                bsp_code="3B",
                side="buy",
                event_time="2026-07-30 14:50:00",
                state="STRUCTURAL_CANDIDATE",
            ),
            _event(
                event_id="historical-same-day",
                bsp_code="3B",
                side="buy",
                event_time="2026-07-30 10:30:00",
                state="NESTING_CONFIRMED",
            ),
            {
                **_event(
                    event_id="expired-trigger",
                    bsp_code="1S",
                    side="sell",
                    event_time="2026-07-30 10:00:00",
                    state="TRIGGERED",
                ),
                "freshness": {"fresh": False, "age_minutes": 300},
                "actionability": {"status": "EXPIRED"},
            },
            {
                **_event(
                    event_id="future-invalidated-trigger",
                    bsp_code="1B",
                    side="buy",
                    event_time="2026-07-30 11:00:00",
                    state="TRIGGERED",
                ),
                "actionability": {"status": "INVALIDATED"},
            },
        ],
        "prospective_tail_setups": [
            _event(
                event_id="sell-watch",
                bsp_code="3S",
                side="sell",
                event_time="2026-07-30 15:00:00",
                state="STRUCTURAL_CANDIDATE",
                prospective=True,
            )
        ],
    }

    rows = scanner.extract_daily_candidates(
        event_bundle=payload,
        symbol="sh.600000",
        name="浦发银行",
        market_data_date="2026-07-30",
    )

    assert [row["event_id"] for row in rows] == ["buy-today", "sell-watch"]
    assert rows[0]["side"] == "buy"
    assert rows[0]["candidate_bucket"] == "confirmed"
    assert rows[0]["event_revision"] == "revision-buy-today"
    assert rows[0]["invalidation"]["price"] == 9.8
    assert rows[1]["side"] == "sell"
    assert rows[1]["candidate_bucket"] == "watch"
    assert rows[1]["formal_bsp"] is False
    assert all(row["official_engine"] == "sidepath_same_level" for row in rows)


def test_extract_daily_candidates_excludes_prewatch_tail_without_l0_movement() -> None:
    event = _event(
        event_id="single-l0-prewatch",
        bsp_code="3S",
        side="sell",
        event_time="2026-07-30 15:00:00",
        state="STRUCTURAL_CANDIDATE",
        prospective=True,
    )
    event["watch_stage_eligibility"] = {
        "status": "PREWATCH",
        "reason": "official_l0_movement_not_formed",
        "tail_l0_segment_count": 1,
    }

    rows = scanner.extract_daily_candidates(
        event_bundle={"events": [], "prospective_tail_setups": [event]},
        symbol="sh.600000",
        name="浦发银行",
        market_data_date="2026-07-30",
    )

    assert rows == []


def test_tdx_end_timestamp_includes_1500_bar_at_1501() -> None:
    rows = [
        {"time": "2026-07-30 14:55:00"},
        {"time": "2026-07-30 15:00:00"},
    ]

    selected = scanner._select_closed_rows(
        rows,
        base_level="5M",
        now=datetime(2026, 7, 30, 15, 1),
        bar_time_semantics="end",
    )

    assert [row["time"] for row in selected] == [
        "2026-07-30 14:55:00",
        "2026-07-30 15:00:00",
    ]


def test_candidate_adapter_rejects_current_second_class_without_causal_outbox() -> None:
    supported = (
        ("1B", "buy"),
        ("2B", "buy"),
        ("3B", "buy"),
        ("1S", "sell"),
        ("2S", "sell"),
        ("3S", "sell"),
    )
    with pytest.raises(scanner.OfficialAnalysisError, match="verified_online_causal_outbox"):
        scanner.extract_daily_candidates(
            event_bundle={
                "events": [
                    _event(
                        event_id=f"formal-{code}",
                        bsp_code=code,
                        side=side,
                        event_time=f"2026-07-30 14:{40 + idx:02d}:00",
                        state="TRIGGERED",
                    )
                    for idx, (code, side) in enumerate(supported)
                ]
            },
            symbol="sh.600000",
            name="浦发银行",
            market_data_date="2026-07-30",
        )

    historical = [
        {
            **_event(
                event_id=f"historical-{code}",
                bsp_code=code,
                side=side,
                event_time=f"2026-07-30 14:{40 + idx:02d}:00",
                state="TRIGGERED",
            ),
            "analysis_lane": "historical_morphology",
        }
        for idx, (code, side) in enumerate(supported)
        if code in {"2B", "2S"}
    ]
    rows = scanner.extract_daily_candidates(
        event_bundle={"events": historical},
        symbol="sh.600000",
        name="浦发银行",
        market_data_date="2026-07-30",
    )
    assert {row["bsp_code"] for row in rows} == {"2B", "2S"}
    assert all(row["analysis_lane"] == "historical_morphology" for row in rows)


def test_candidate_adapter_allows_current_second_class_only_with_verified_outbox() -> None:
    fingerprint = "f" * 64
    provenance = {
        "schema_version": "a_share_causal_observer_v1",
        "confirmed_source": "online_outbox_only",
        "strategy_fingerprint": fingerprint,
    }
    online_events = [
        {
            **_event(
                event_id="online-2b",
                bsp_code="2B",
                side="buy",
                event_time="2026-07-30 14:55:00",
                state="TRIGGERED",
            ),
            "strategy_fingerprint": fingerprint,
            "online_provenance": provenance,
        },
        {
            **_event(
                event_id="online-2s",
                bsp_code="2S",
                side="sell",
                event_time="2026-07-30 14:56:00",
                state="TRIGGERED",
            ),
            "strategy_fingerprint": fingerprint,
            "online_provenance": provenance,
        },
    ]
    rows = scanner.extract_daily_candidates(
        event_bundle={
            "events": online_events,
            "causal_observer": {
                "schema_version": "a_share_causal_observer_v1",
                "capability": "enabled",
                "gate": {
                    "passed": True,
                    "publishable": True,
                    "confirmed_source": "online_outbox_only",
                },
                "outbox": [dict(item) for item in online_events],
            },
        },
        symbol="sh.600000",
        name="娴﹀彂閾惰",
        market_data_date="2026-07-30",
    )

    assert {row["bsp_code"] for row in rows} == {"2B", "2S"}
    assert all(row["analysis_lane"] == "current_confirmed" for row in rows)


@pytest.mark.parametrize(
    "mutation",
    ["schema", "gate", "outbox", "event_id", "event_revision", "fingerprint", "provenance"],
)
def test_candidate_adapter_rejects_invalid_verified_causal_outbox(mutation: str) -> None:
    fingerprint = "f" * 64
    provenance = {
        "schema_version": "a_share_causal_observer_v1",
        "confirmed_source": "online_outbox_only",
        "strategy_fingerprint": fingerprint,
    }
    event = {
        **_event(
            event_id="online-2b",
            bsp_code="2B",
            side="buy",
            event_time="2026-07-30 14:55:00",
            state="TRIGGERED",
        ),
        "strategy_fingerprint": fingerprint,
        "online_provenance": provenance,
    }
    observer = {
        "schema_version": "a_share_causal_observer_v1",
        "capability": "enabled",
        "gate": {
            "passed": True,
            "publishable": True,
            "confirmed_source": "online_outbox_only",
        },
        "outbox": [dict(event)],
    }
    if mutation == "schema":
        observer["schema_version"] = "flags_only_not_causal"
    elif mutation == "gate":
        observer["gate"]["passed"] = False
    elif mutation == "outbox":
        observer["outbox"] = []
    elif mutation == "event_id":
        observer["outbox"][0]["event_id"] = "other-event"
    elif mutation == "event_revision":
        observer["outbox"][0]["event_revision"] = "other-revision"
    elif mutation == "fingerprint":
        observer["outbox"][0]["strategy_fingerprint"] = "e" * 64
    elif mutation == "provenance":
        observer["outbox"][0]["online_provenance"] = {
            **provenance,
            "confirmed_source": "not_online",
        }

    with pytest.raises(
        scanner.OfficialAnalysisError,
        match="verified_online_causal_outbox",
    ):
        scanner.extract_daily_candidates(
            event_bundle={"events": [event], "causal_observer": observer},
            symbol="sh.600000",
            name="娴﹀彂閾惰",
            market_data_date="2026-07-30",
        )


def test_official_snapshot_analysis_uses_current_rust_and_contract_chain(
    monkeypatch,
    tmp_path,
) -> None:
    calls: list[str] = []
    expect_cold = True

    def fake_rust(
        rows,
        csv_path,
        rust_bin,
        base_level,
        timeout_seconds,
        *,
        reconcile_stale_segments=False,
    ):
        calls.append("rust_l0")
        assert Path(rust_bin).name == "seg_runner.exe"
        assert base_level == "5M"
        assert reconcile_stale_segments is expect_cold
        return {"segments": [{"idx": 1}, {"idx": 2}, {"idx": 3}]}

    def fake_build(l0, *, symbol, base_level):
        calls.append("build_l0_to_l4")
        from chan_recursive_engine.pipeline.v26_tail_scope import resolve_tail_scope

        scope = resolve_tail_scope(l0, "L0")
        if expect_cold:
            assert scope is not None
            assert scope["scope_evidence"]["cold_full_initialization"] is True
        else:
            assert scope is None
        return {"levels": {"L0": {"segments": list(l0)}}}

    def fake_prepare(bundle):
        calls.append("prepare_official")
        return {
            **bundle,
            "levels": {
                **bundle["levels"],
                "L1": {"segments": []},
                "L2": {"segments": []},
                "L3": {"segments": []},
                "L4": {"segments": []},
            },
        }

    def fake_validate(bundle):
        calls.append("validate_contract")
        return {
            "passed": True,
            "bundle_revision": "bundle-r1",
            "errors": [],
        }

    def fake_signals(bundle, **kwargs):
        calls.append("official_bsp")
        return {
            "signal_status": "ok",
            "signal_failures": {},
            "bsp_events": {
                "status": "ok",
                "official_engine": "sidepath_same_level",
                "events": [],
                "prospective_tail_setups": [],
                "prospective_tail_diagnostics": {"status": "ok"},
            },
        }

    monkeypatch.setattr(scanner, "run_rust_l0", fake_rust)
    monkeypatch.setattr(scanner, "build_l0_to_l4_delivery", fake_build)
    monkeypatch.setattr(scanner, "prepare_official_same_level_bundle", fake_prepare)
    monkeypatch.setattr(scanner, "validate_l0_to_l4_sidepath_bundle", fake_validate)
    monkeypatch.setattr(scanner, "build_sidepath_signal_payloads", fake_signals)
    monkeypatch.setattr(
        scanner.l0_whole_priority,
        "rule_configuration",
        lambda: {
            "ruleset": "ver9",
            "endpoint_policy": "legacy_compatible",
            "rule_version": "fixture-v51",
        },
    )

    result = scanner.analyze_official_snapshot(
        symbol="sh.600000",
        base_level="5M",
        klines=[
            {
                "time": "2026-07-30 14:50:00",
                "open": 10.0,
                "high": 10.3,
                "low": 9.9,
                "close": 10.2,
                "volume": 1000,
            }
        ],
        rust_bin=tmp_path / "seg_runner.exe",
        rust_timeout_seconds=30,
    )

    assert calls == [
        "rust_l0",
        "build_l0_to_l4",
        "prepare_official",
        "validate_contract",
        "official_bsp",
    ]
    assert result["official_engine"] == "sidepath_same_level"
    assert result["contract_validation"]["bundle_revision"] == "bundle-r1"
    assert result["level_counts"] == {"L0": 3, "L1": 0, "L2": 0, "L3": 0, "L4": 0}
    assert result["cold_initialization"] == {
        "enabled": True,
        "ruleset": "ver9",
        "endpoint_policy": "legacy_compatible",
        "rule_version": "fixture-v51",
    }
    assert result["source_scope"] == {
        "scope": "configured_current_input",
        "first_time": "2026-07-30 14:50:00",
        "last_time": "2026-07-30 14:50:00",
        "input_bar_count": 1,
        "rust_l0_segment_count": 3,
        "prior_structural_partition_supplied": False,
        "complete_current_rust_output": True,
        "instrument_lifetime_claimed": False,
    }
    from chan_recursive_engine.pipeline.v26_tail_scope import resolve_tail_scope

    assert resolve_tail_scope([{"idx": 1}], "L0") is None

    expect_cold = False
    monkeypatch.setattr(
        scanner.l0_whole_priority,
        "rule_configuration",
        lambda: {
            "ruleset": "strict",
            "endpoint_policy": "strict",
            "rule_version": "fixture-strict",
        },
    )
    strict_result = scanner.analyze_official_snapshot(
        symbol="sh.600000",
        base_level="5M",
        klines=[
            {
                "time": "2026-07-30 14:50:00",
                "open": 10.0,
                "high": 10.3,
                "low": 9.9,
                "close": 10.2,
                "volume": 1000,
            }
        ],
        rust_bin=tmp_path / "seg_runner.exe",
        rust_timeout_seconds=30,
    )
    assert strict_result["cold_initialization"]["enabled"] is False
    assert resolve_tail_scope([{"idx": 1}], "L0") is None

    with pytest.raises(
        scanner.OfficialAnalysisError,
        match="anchor_ledger_injection_forbidden",
    ):
        scanner.analyze_official_snapshot(
            symbol="sh.600000",
            base_level="5M",
            klines=[
                {
                    "time": "2026-07-30 14:50:00",
                    "open": 10.0,
                    "high": 10.3,
                    "low": 9.9,
                    "close": 10.2,
                    "volume": 1000,
                }
            ],
            rust_bin=tmp_path / "seg_runner.exe",
            first_class_anchor_ledger=[{"event_id": "injected"}],
        )

    monkeypatch.setattr(
        scanner,
        "build_sidepath_signal_payloads",
        lambda *args, **kwargs: {
            "signal_status": "warning",
            "signal_failures": {"prospective": "fixture failure"},
            "bsp_events": {
                "status": "ok",
                "events": [],
                "prospective_tail_setups": [],
                "prospective_tail_diagnostics": {
                    "status": "unavailable",
                    "reason": "fixture failure",
                },
            },
        },
    )
    with pytest.raises(
        scanner.OfficialAnalysisError,
        match="official_prospective_tail_unavailable",
    ):
        scanner.analyze_official_snapshot(
            symbol="sh.600000",
            base_level="5M",
            klines=[
                {
                    "time": "2026-07-30 15:00:00",
                    "open": 10,
                    "high": 10.2,
                    "low": 9.9,
                    "close": 10.1,
                    "volume": 100,
                }
            ],
            rust_bin=tmp_path / "seg_runner.exe",
            require_prospective=True,
        )


def test_scan_symbol_fails_closed_when_requested_trade_date_is_missing(
    monkeypatch,
    tmp_path,
) -> None:
    analyzed = False

    def fake_fetch(**kwargs):
        return [
            {
                "time": "2026-07-29 14:55:00",
                "open": 10,
                "high": 10.2,
                "low": 9.9,
                "close": 10.1,
                "volume": 100,
            }
        ]

    def fail_if_analyzed(**kwargs):
        nonlocal analyzed
        analyzed = True
        raise AssertionError("stale bars must not reach the analysis engine")

    monkeypatch.setattr(scanner, "analyze_official_snapshot", fail_if_analyzed)

    result = scanner.scan_symbol(
        stock={"symbol": "sh.600000", "name": "浦发银行"},
        config={
            "base_level": "5M",
            "end_date": "2026-07-30",
            "lookback_days": 30,
            "cache_root": str(tmp_path / "cache"),
            "min_kline_count": 1,
            "refresh": True,
            "require_trade_date_match": True,
            "rust_bin": str(tmp_path / "seg_runner.exe"),
        },
        fetcher=fake_fetch,
    )

    assert result["ok"] is False
    assert result["reason"] == "requested_trade_date_not_available"
    assert result["requested_trade_date"] == "2026-07-30"
    assert result["market_data_date"] == "2026-07-29"
    assert analyzed is False


def test_no_refresh_is_strictly_offline_on_cache_miss(tmp_path) -> None:
    fetched = False

    def forbidden_fetch(**kwargs):
        nonlocal fetched
        fetched = True
        raise AssertionError("strict offline mode must not call the network")

    result = scanner.scan_symbol(
        stock={"symbol": "sh.600000", "name": "浦发银行"},
        config={
            "base_level": "5M",
            "end_date": "2026-07-30",
            "lookback_days": 30,
            "cache_root": str(tmp_path / "missing-cache"),
            "min_kline_count": 1,
            "refresh": False,
            "require_trade_date_match": True,
            "rust_bin": str(tmp_path / "seg_runner.exe"),
        },
        fetcher=forbidden_fetch,
    )

    assert result["ok"] is False
    assert result["reason"] == "offline_cache_miss"
    assert fetched is False


def test_refresh_with_cache_fetches_only_overlapping_tail(tmp_path) -> None:
    cache_root = tmp_path / "cache"
    scanner.write_cached_klines(
        cache_root,
        "sh.600000",
        [
            {
                "time": "2026-07-28 15:00:00",
                "open": 10,
                "high": 10.2,
                "low": 9.9,
                "close": 10.1,
                "volume": 100,
            }
        ],
        base_level="5M",
    )
    captured: dict[str, datetime] = {}

    def fake_fetch(**kwargs):
        captured["start"] = kwargs["start_dt"]
        return [
            {
                "time": "2026-07-30 15:00:00",
                "open": 10.1,
                "high": 10.3,
                "low": 10.0,
                "close": 10.2,
                "volume": 120,
            }
        ]

    rows = scanner._load_rows(
        symbol="sh.600000",
        config={
            "cache_root": str(cache_root),
            "base_level": "5M",
            "refresh": True,
            "refresh_overlap_days": 5,
        },
        start_dt=datetime(2026, 1, 1),
        end_dt_exclusive=datetime(2026, 7, 31),
        fetcher=fake_fetch,
    )

    assert captured["start"] == datetime(2026, 7, 23, 15, 0)
    assert [row["time"] for row in rows] == [
        "2026-07-28 15:00:00",
        "2026-07-30 15:00:00",
    ]


def test_refresh_failure_preserves_and_uses_existing_cache(
    monkeypatch,
    tmp_path,
) -> None:
    cache_root = tmp_path / "cache"
    cached_row = {
        "time": "2026-07-30 15:00:00",
        "open": 10,
        "high": 10.2,
        "low": 9.9,
        "close": 10.1,
        "volume": 100,
    }
    scanner.write_cached_klines(
        cache_root,
        "sh.600000",
        [cached_row],
        base_level="5M",
    )
    before = scanner.load_cached_klines(
        cache_root,
        "sh.600000",
        "5M",
    )

    monkeypatch.setattr(
        scanner,
        "fetch_symbol_klines",
        lambda **kwargs: (_ for _ in ()).throw(
            RuntimeError("tdx hosts unavailable")
        ),
    )

    rows = scanner._load_rows(
        symbol="sh.600000",
        config={
            "cache_root": str(cache_root),
            "base_level": "5M",
            "refresh": True,
            "refresh_overlap_days": 5,
        },
        start_dt=datetime(2026, 7, 1),
        end_dt_exclusive=datetime(2026, 7, 31),
        fetcher=None,
    )

    after = scanner.load_cached_klines(
        cache_root,
        "sh.600000",
        "5M",
    )
    assert rows == before
    assert after == before


def test_same_day_partial_session_is_not_reported_as_daily_close(
    monkeypatch,
    tmp_path,
) -> None:
    def fake_fetch(**kwargs):
        return [
            {
                "time": "2026-07-30 10:30:00",
                "open": 10,
                "high": 10.2,
                "low": 9.9,
                "close": 10.1,
                "volume": 100,
            }
        ]

    monkeypatch.setattr(
        scanner,
        "analyze_official_snapshot",
        lambda **kwargs: (_ for _ in ()).throw(
            AssertionError("partial sessions must not be analyzed")
        ),
    )
    result = scanner.scan_symbol(
        stock={"symbol": "sh.600000", "name": "浦发银行"},
        config={
            "base_level": "5M",
            "end_date": "2026-07-30",
            "lookback_days": 30,
            "cache_root": str(tmp_path / "cache"),
            "min_kline_count": 1,
            "refresh": True,
            "require_trade_date_match": True,
            "require_session_close": True,
            "session_close_min_time": "15:00:00",
            "rust_bin": str(tmp_path / "seg_runner.exe"),
        },
        fetcher=fake_fetch,
    )

    assert result["ok"] is False
    assert result["reason"] == "market_session_not_closed_in_data"


def test_entrypoint_no_longer_routes_to_legacy_a_share_analysis() -> None:
    text = (
        ROOT / "scripts" / "a_share" / "run_daily_recommendation.py"
    ).read_text(encoding="utf-8")

    assert "from a_share_scanner" in text
    assert "chan_recursive_engine.a_share.batch_runner" not in text
    assert "evaluate_buy_points" not in text


def test_official_report_separates_buy_sell_and_uses_required_fonts(
    tmp_path,
) -> None:
    candidates = scanner.extract_daily_candidates(
        event_bundle={
            "events": [
                _event(
                    event_id="buy-confirmed",
                    bsp_code="3B",
                    side="buy",
                    event_time="2026-07-30 14:55:00",
                    state="TRIGGERED",
                )
            ],
            "prospective_tail_setups": [
                _event(
                    event_id="sell-watch",
                    bsp_code="1S",
                    side="sell",
                    event_time="2026-07-30 15:00:00",
                    state="STRUCTURAL_CANDIDATE",
                    prospective=True,
                )
            ],
        },
        symbol="sh.600000",
        name="浦发银行",
        market_data_date="2026-07-30",
    )
    files = write_daily_reports(
        scan={
            "official_engine": "sidepath_same_level",
            "bsp_rules_revision": "rules-r1",
            "stock_count": 1,
            "success_count": 1,
            "failure_count": 0,
            "counts": {
                "buy_confirmed": 1,
                "buy_watch": 0,
                "sell_confirmed": 0,
                "sell_watch": 1,
            },
            "coverage": {
                "second_class_complete": False,
                "historical_second_class_morphology": True,
                "current_second_class_once_daily_available": False,
            },
            "candidates": candidates,
            "results": [],
        },
        output_dir=tmp_path,
        trade_date="2026-07-30",
    )

    payload = json.loads(Path(files["json"]).read_text(encoding="utf-8"))
    assert payload["schema_version"] == "a_share_official_bsp_candidates_v2"
    assert {row["side"] for row in payload["candidates"]} == {"buy", "sell"}
    page = Path(files["html"]).read_text(encoding="utf-8")
    assert 'font-family: KaiTi, "楷体"' in page
    assert 'font-family: "Times New Roman"' in page
    assert "历史二买/二卖按形态确认" in page
    assert "当下二买/二卖仍须实时一类锚点和区间套确认" in page


def test_batch_output_is_deterministic_across_serial_and_thread_modes(
    monkeypatch,
) -> None:
    def fake_scan_symbol(*, stock, config, fetcher=None):
        symbol = str(stock["symbol"])
        if symbol.endswith("000"):
            time.sleep(0.02)
        return {
            "symbol": symbol,
            "name": str(stock["name"]),
            "ok": True,
            "reason": "ok",
            "historical_morphology_event_count": 2,
            "official_event_count": 1,
            "prospective_tail_setup_count": 1,
            "prewatch_tail_setup_count": 3,
            "candidates": [
                {
                    "rank": 0,
                    "symbol": symbol,
                    "name": str(stock["name"]),
                    "side": "buy",
                    "candidate_bucket": "watch",
                    "event_time": "2026-07-30 14:55:00",
                    "bsp_code": "3B",
                    "event_id": f"event-{symbol}",
                }
            ],
        }

    monkeypatch.setattr(scanner, "scan_symbol", fake_scan_symbol)
    stocks = [
        {"symbol": "sh.600000", "name": "甲"},
        {"symbol": "sz.000001", "name": "乙"},
    ]
    base = {
        "end_date": "2026-07-30",
        "top_n": 20,
        "watch_n": 80,
        "include_sides": ["buy", "sell"],
    }
    serial = scanner.run_daily_scan(
        stocks=stocks,
        config={**base, "max_workers": 1},
        fetcher=lambda **kwargs: [],
    )
    threaded = scanner.run_daily_scan(
        stocks=stocks,
        config={**base, "max_workers": 2, "executor": "thread"},
        fetcher=lambda **kwargs: [],
    )

    assert serial["candidates"] == threaded["candidates"]
    assert serial["analysis_lane_counts"] == {
        "historical_morphology": 4,
        "current_growth": 2,
        "watch": 2,
        "prewatch": 6,
    }


def test_scan_is_blocked_when_success_ratio_is_below_gate(
    monkeypatch,
) -> None:
    def fake_scan_symbol(*, stock, config, fetcher=None):
        ok = str(stock["symbol"]) == "sh.600000"
        return {
            "symbol": str(stock["symbol"]),
            "name": str(stock["name"]),
            "ok": ok,
            "reason": "ok" if ok else "fixture_failure",
            "candidates": [],
        }

    monkeypatch.setattr(scanner, "scan_symbol", fake_scan_symbol)
    result = scanner.run_daily_scan(
        stocks=[
            {"symbol": "sh.600000", "name": "甲"},
            {"symbol": "sz.000001", "name": "乙"},
        ],
        config={
            "end_date": "2026-07-30",
            "max_workers": 1,
            "top_n": 20,
            "watch_n": 80,
            "min_success_ratio": 0.95,
        },
        fetcher=lambda **kwargs: [],
    )

    assert result["status"] == "blocked"
    assert result["publishable"] is False
    assert result["success_ratio"] == 0.5
    assert result["coverage_gate"]["passed"] is False


def test_invalid_cache_is_deterministic_and_never_fetches_offline(
    monkeypatch,
    tmp_path: Path,
) -> None:
    cache_path = tmp_path / "5M" / "sh_600000.json"
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    cache_path.write_text(
        json.dumps(
            {
                "symbol": "sh.600000",
                "base_level": "5M",
                "bar_time_semantics": "end",
                "market": "cn_sh_sz",
                "rows": [
                    {
                        "time": "2026-07-30 15:00:00",
                        "open": 10,
                        "high": 10.2,
                        "low": 9.9,
                        "close": 10.1,
                        "volume": 1e-13,
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(
        scanner,
        "fetch_symbol_klines",
        lambda **kwargs: (_ for _ in ()).throw(AssertionError("offline fetch")),
    )
    result = scanner.scan_symbol(
        stock={"symbol": "sh.600000", "name": "娴﹀彂閾惰"},
        config={
            "end_date": "2026-07-30",
            "lookback_days": 30,
            "cache_root": str(tmp_path),
            "refresh": False,
            "min_kline_count": 1,
        },
    )
    assert result["ok"] is False
    assert result["failure_code"] == "invalid_kline"
    assert result["failure_class"] == "deterministic"


def test_invalid_cache_full_repair_surfaces_tdx_transport_and_preserves_file(
    tmp_path: Path,
) -> None:
    cache_path = tmp_path / "5M" / "sh_600000.json"
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    cache_path.write_text(
        json.dumps(
            {
                "symbol": "sh.600000",
                "base_level": "5M",
                "bar_time_semantics": "end",
                "market": "cn_sh_sz",
                "rows": [
                    {
                        "time": "2026-07-30 15:00:00",
                        "open": 10,
                        "high": 10.2,
                        "low": 9.9,
                        "close": 10.1,
                        "volume": 1e-13,
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    before = cache_path.read_bytes()

    def typed_transport(**kwargs):
        raise TdxTransportError("tdx_hq_connect_failed: timeout")

    result = scanner.scan_symbol(
        stock={"symbol": "sh.600000", "name": "浦发银行"},
        config={
            "end_date": "2026-07-30",
            "lookback_days": 30,
            "cache_root": str(tmp_path),
            "refresh": True,
            "min_kline_count": 800,
            "require_trade_date_match": True,
        },
        fetcher=typed_transport,
    )
    assert result["ok"] is False
    assert result["failure_code"] == "tdx_transport"
    assert result["failure_class"] == "transient"
    assert cache_path.read_bytes() == before
