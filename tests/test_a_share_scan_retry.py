from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from _paths import add_project_paths
add_project_paths()

from a_share_scanner import scanner  # noqa: E402
from chan_recursive_engine.io.data_sources import TdxTransportError  # noqa: E402


def test_scan_retry_only_transient_and_preserves_attempt_history(monkeypatch) -> None:
    calls = {"transient": 0, "deterministic": 0}
    def fake(stock, config, fetcher=None):
        symbol = stock["symbol"]
        calls["transient" if symbol.endswith("000") else "deterministic"] += 1
        if symbol.endswith("000") and calls["transient"] == 1:
            return {"symbol": symbol, "ok": False, "reason": "network timeout", "candidates": []}
        return {"symbol": symbol, "ok": symbol.endswith("000"), "reason": "ok" if symbol.endswith("000") else "invalid kline time", "candidates": []}
    monkeypatch.setattr(scanner, "scan_symbol", fake)
    result = scanner.run_daily_scan(
        stocks=[{"symbol": "sh.600000", "name": "A"}, {"symbol": "sh.600001", "name": "B"}],
        config={"max_workers": 1, "scan_max_attempts": 2, "min_success_ratio": 0},
    )
    rows = {row["symbol"]: row for row in result["results"]}
    assert len(rows["sh.600000"]["attempt_history"]) == 2
    assert len(rows["sh.600001"]["attempt_history"]) == 1
    assert result["coverage_gate"]["deterministic_failure_count"] == 1


def test_tdx_transport_exception_is_retryable_and_typed(monkeypatch) -> None:
    calls = 0

    def fake(stock, config, fetcher=None):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise TdxTransportError("tdx_hq_connect_failed: timeout")
        return {
            "symbol": stock["symbol"],
            "ok": True,
            "reason": "ok",
            "candidates": [],
        }

    monkeypatch.setattr(scanner, "scan_symbol", fake)
    result = scanner.run_daily_scan(
        stocks=[{"symbol": "sh.600000", "name": "A"}],
        config={"max_workers": 1, "scan_max_attempts": 2, "min_success_ratio": 0},
    )
    row = result["results"][0]
    assert calls == 2
    assert len(row["attempt_history"]) == 2
    assert row["attempt_history"][0]["failure_class"] == "transient"
    assert row["ok"] is True
