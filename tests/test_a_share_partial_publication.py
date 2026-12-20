from __future__ import annotations

import sys
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from _paths import add_project_paths

add_project_paths()

from a_share_scanner import scanner  # noqa: E402


def _stock(symbol: str) -> dict[str, str]:
    return {"symbol": symbol, "name": symbol}


def _run(monkeypatch, rows, *, policy="successful_stocks", expected_count=None):
    by_symbol = {row["input_symbol"]: dict(row) for row in rows}

    def fake_scan_symbol(*, stock, config, fetcher=None):
        row = dict(by_symbol[stock["symbol"]])
        row.pop("input_symbol")
        return row

    monkeypatch.setattr(scanner, "scan_symbol", fake_scan_symbol)
    stocks = [_stock(row["input_symbol"]) for row in rows]
    return scanner.run_daily_scan(
        stocks=stocks,
        config={
            "max_workers": 1,
            "scan_max_attempts": 1,
            "publication_policy": policy,
            "expected_stock_count": (
                len(stocks) if expected_count is None else expected_count
            ),
            "strict_production_gate": True,
            "top_n": 20,
            "watch_n": 0,
        },
    )


def test_successful_stocks_policy_publishes_only_valid_rows(monkeypatch) -> None:
    leaked = {
        "side": "buy",
        "candidate_bucket": "confirmed",
        "signal_kind": "divergence_fractal",
        "signal_confirmed": True,
        "bsp_code": "1B",
        "symbol": "bad",
    }
    rows = [
        {
            "input_symbol": "sh.600000",
            "symbol": "sh.600000",
            "ok": True,
            "reason": "ok",
            "candidates": [],
            "prediction_signals": [],
        },
        {
            "input_symbol": "sh.600001",
            "symbol": "sh.600001",
            "ok": False,
            "reason": "invalid structure",
            "failure_class": "deterministic",
            "candidates": [leaked],
        },
        {
            "input_symbol": "sh.600002",
            "symbol": "sh.600002",
            "ok": False,
            "reason": "network timeout",
            "failure_class": "transient",
            "candidates": [leaked],
        },
        {
            "input_symbol": "sh.600003",
            "symbol": "sh.600003",
            "ok": False,
            "reason": "worker unknown",
            "failure_class": "unknown",
            "candidates": [leaked],
        },
    ]

    result = _run(monkeypatch, rows)

    assert result["status"] == "partial"
    assert result["publishable"] is True
    assert result["success_ratio"] == 0.25
    assert result["candidate_count"] == 0
    assert result["candidates"] == []
    assert result["formal_signals"] == []
    assert result["coverage_gate"] == {
        **result["coverage_gate"],
        "passed": True,
        "publication_policy": "successful_stocks",
        "partial_results": True,
        "failure_ratio_gate_applied": False,
        "min_success_ratio": None,
        "max_failure_count": None,
        "max_deterministic_failure_ratio": None,
        "max_transient_failure_ratio": None,
        "unknown_failure_count": 1,
        "exact_once_results_passed": True,
    }


@pytest.mark.parametrize("bad_symbol", ["sh.600000", ""])
def test_successful_stocks_policy_rejects_duplicate_or_missing_result_identity(
    monkeypatch, bad_symbol: str
) -> None:
    result = _run(
        monkeypatch,
        [
            {
                "input_symbol": "sh.600000",
                "symbol": "sh.600000",
                "ok": True,
                "reason": "ok",
                "candidates": [],
            },
            {
                "input_symbol": "sh.600001",
                "symbol": bad_symbol,
                "ok": True,
                "reason": "ok",
                "candidates": [],
            },
        ],
    )

    assert result["publishable"] is False
    assert result["coverage_gate"]["reason"] == "result_identity_mismatch"
    assert result["coverage_gate"]["exact_once_results_passed"] is False


def test_successful_stocks_policy_rejects_all_failures(monkeypatch) -> None:
    result = _run(
        monkeypatch,
        [
            {
                "input_symbol": "sh.600000",
                "symbol": "sh.600000",
                "ok": False,
                "reason": "invalid structure",
                "failure_class": "deterministic",
                "candidates": [],
            }
        ],
    )

    assert result["status"] == "failed"
    assert result["publishable"] is False
    assert result["coverage_gate"]["reason"] == "no_successful_stocks"


def test_successful_stocks_policy_requires_expected_universe_match(monkeypatch) -> None:
    result = _run(
        monkeypatch,
        [
            {
                "input_symbol": "sh.600000",
                "symbol": "sh.600000",
                "ok": True,
                "reason": "ok",
                "candidates": [],
            }
        ],
        expected_count=2,
    )

    assert result["publishable"] is False
    assert result["coverage_gate"]["reason"] == "expected_stock_count_mismatch"
    assert result["coverage_gate"]["expected_count_passed"] is False


def test_legacy_policy_keeps_ratio_gate(monkeypatch) -> None:
    rows = [
        {
            "input_symbol": "sh.600000",
            "symbol": "sh.600000",
            "ok": True,
            "reason": "ok",
            "candidates": [],
        },
        {
            "input_symbol": "sh.600001",
            "symbol": "sh.600001",
            "ok": False,
            "reason": "invalid structure",
            "failure_class": "deterministic",
            "candidates": [],
        },
    ]
    result = _run(monkeypatch, rows, policy="coverage_thresholds")

    assert result["publishable"] is False
    assert result["coverage_gate"]["failure_ratio_gate_applied"] is True
    assert result["coverage_gate"]["max_deterministic_failure_ratio"] == 0.03
