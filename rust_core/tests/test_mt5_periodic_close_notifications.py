from __future__ import annotations

import importlib.util
import json
import sys
from datetime import datetime, timedelta
from pathlib import Path


RUST = Path(__file__).resolve().parents[1]
SCRIPTS = RUST / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))
SPEC = importlib.util.spec_from_file_location(
    "periodic_close_notification_test", SCRIPTS / "run_mt5_periodic_sync.py"
)
periodic = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(periodic)


def test_fixed_18_config_enables_close_schedule_and_local_marker_notifications() -> None:
    config = json.loads((RUST / "config" / "mt5_sync.18.json").read_text(encoding="utf-8"))
    assert len(config["symbols"]) == 18
    assert config["rest_between_cycles_seconds"] == 60
    assert config["schedule_on_base_bar_close"] is True
    assert config["base_bar_close_grace_seconds"] == 5
    assert config["local_marker_notifications_enabled"] is True


def test_close_schedule_waits_for_next_close_then_catches_latest_without_fixed_sleep() -> None:
    clock = [datetime(2026, 11, 29, 10, 0, 20)]
    calls: list[datetime] = []
    sleeps: list[float] = []

    def now() -> datetime:
        return clock[0]

    def sleep(seconds: float) -> None:
        sleeps.append(seconds)
        clock[0] += timedelta(seconds=seconds)

    def run(_cycle: int, _symbols: list[str]) -> None:
        calls.append(clock[0])
        clock[0] += timedelta(seconds=130)

    periodic._run_periodically(
        run,
        rest_seconds=60,
        sleeper=sleep,
        now_fn=now,
        max_cycles=2,
        symbols=["XAUUSD"],
        bar_close_period_seconds=60,
        bar_close_grace_seconds=5,
    )

    assert calls == [
        datetime(2026, 11, 29, 10, 1, 5),
        datetime(2026, 11, 29, 10, 3, 15),
    ]
    assert sleeps == [45.0]


def test_run_once_notification_gate_does_not_touch_ledger(tmp_path: Path) -> None:
    from mt5_sync_support.local_marker_notifications import (
        apply_local_marker_notifications_to_cycle_manifest,
    )

    state_path = tmp_path / "ledger.json"
    manifest: dict = {"results": []}
    result = apply_local_marker_notifications_to_cycle_manifest(
        manifest=manifest,
        enabled=True,
        state_path=state_path,
        allow_delivery=False,
        notifier=lambda *_: (_ for _ in ()).throw(AssertionError("must not notify")),
    )
    assert result["reason"] == "run_once_delivery_disabled"
    assert not state_path.exists()


def test_run_cycle_delivers_each_completed_result_to_parent_callback(
    monkeypatch, tmp_path: Path
) -> None:
    import mt5_sync_engine as engine

    order: list[str] = []

    def result_callback(result: dict) -> dict:
        order.append(f"callback:{result['symbol']}")
        return {"delivery": "attempted_immediately"}

    def supervised(jobs, _worker, _count, _timeout, **kwargs):
        result = {
            "symbol": jobs[0]["symbol"], "base_level": jobs[0]["base_level"],
            "status": "ok", "ok": True, "bars": 1, "elapsed": 1.0,
        }
        kwargs["progress_callback"]({
            "type": "job_finished", "job_id": jobs[0]["_router_job_id"],
            "symbol": result["symbol"], "base_level": result["base_level"],
            "result": result, "elapsed": 1.0,
        })
        assert order == ["callback:XAUUSD"]
        return [result]

    monkeypatch.setattr(engine, "_run_jobs_supervised", supervised)
    manifest = engine.run_cycle(
        symbols=["XAUUSD"], base_levels=["1M"],
        output_dir=tmp_path / "out", mt5_dir=tmp_path / "mt5", rust_bin="unused",
        window_days=1, overlap_days=1, fetch_chunk_days=1, max_depth=4,
        start_date="2026-01-01", end_date="2026-01-02", max_workers=1,
        job_timeout_seconds=1, result_callback=result_callback,
    )
    assert manifest["ok"] == 1
    assert manifest["result_callback_outcomes"] == [{
        "job_id": "XAUUSD:1M:0", "symbol": "XAUUSD", "base_level": "1M",
        "status": "ok", "callback_result": {"delivery": "attempted_immediately"},
        "callback_status": "completed",
    }]


def test_immediate_callback_requires_current_source_contract_and_receipt(
    tmp_path: Path,
) -> None:
    calls: list[str] = []
    current = {"revision": "same"}

    def validate(_directory, stubs, *, profile):
        calls.append(f"contract:{stubs[0]}:{profile}")
        return [], {"complete_count": 1, "stub_count": 1}

    def consume(*, manifest, state_path):
        calls.append(f"notify:{manifest['results'][0]['symbol']}:{state_path.name}")
        return {"notified": True, "reason": "accepted", "scan_failures": []}

    callback = periodic._build_immediate_local_marker_result_callback(
        enabled=True, allow_delivery=True, validate_contracts=True,
        mt5_dir=tmp_path / "mt5", state_path=tmp_path / "ledger.json",
        contract_validator=validate, notification_consumer=consume,
        source_fingerprint=lambda: dict(current),
    )
    assert callback is not None
    result = callback({"symbol": "XAUUSD", "base_level": "1M", "status": "ok", "ok": True})
    assert result["delivery"] == "attempted_immediately"
    assert calls == [
        "contract:XAUUSD_KL_TYPE_K_1M:sidepath",
        "notify:XAUUSD:ledger.json",
    ]

    calls.clear()
    current["revision"] = "changed"
    deferred = callback({"symbol": "EURUSD", "base_level": "1M", "status": "ok", "ok": True})
    assert deferred["delivery"] == "deferred_to_cycle_end"
    assert deferred["reason"] == periodic.RUNTIME_SOURCE_DRIFT
    assert calls == []


def test_immediate_callback_falls_back_when_single_symbol_contract_fails(
    tmp_path: Path,
) -> None:
    callback = periodic._build_immediate_local_marker_result_callback(
        enabled=True, allow_delivery=True, validate_contracts=True,
        mt5_dir=tmp_path / "mt5", state_path=tmp_path / "ledger.json",
        contract_validator=lambda *_args, **_kwargs: (["injected contract failure"], {}),
        notification_consumer=lambda **_kwargs: (_ for _ in ()).throw(
            AssertionError("must not notify without a valid contract")
        ),
        source_fingerprint=lambda: {"revision": "same"},
    )
    assert callback is not None
    result = callback({"symbol": "XAUUSD", "base_level": "1M", "status": "ok", "ok": True})
    assert result["delivery"] == "deferred_to_cycle_end"
    assert result["reason"] == "per_symbol_contract_validation_failed"
    assert result["contract_errors"] == ["injected contract failure"]
