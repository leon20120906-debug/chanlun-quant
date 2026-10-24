from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

import mt5_sync_engine as engine
from chan_recursive_engine.pipeline.same_level_delivery import sidepath_algorithm_revision
from mt5_sync_support import job as sync_job
from mt5_sync_support.sync_receipt import build_receipt, probe_window, receipt_path


STUB = "XAUUSD_KL_TYPE_K_1M"


def _rows() -> list[dict[str, object]]:
    rows = [
        {"time": f"2026-01-01 00:{minute:02d}:00", "open": 1.0 + minute, "close": 1.1 + minute}
        for minute in range(20)
    ]
    rows.append({"time": "2026-01-01 00:20:00", "open": 21.0, "close": 21.1})
    return rows


def _fixture(tmp_path: Path) -> tuple[Path, Path, list[dict[str, object]]]:
    symbol_dir = tmp_path / "symbol"
    mt5_dir = tmp_path / "mt5"
    symbol_dir.mkdir()
    mt5_dir.mkdir()
    names = [
        f"local:{STUB}_L0_to_L4_manifest.json",
        f"local:{STUB}_L0_to_L4_sidepath_state.json",
        f"mt5:{STUB}_L0.json",
    ]
    for key in names:
        scope, name = key.split(":", 1)
        (mt5_dir if scope == "mt5" else symbol_dir / name).parent.mkdir(parents=True, exist_ok=True)
        (mt5_dir if scope == "mt5" else symbol_dir) .joinpath(name).write_text("{}", encoding="utf-8")
    rows = _rows()
    result = {
        "symbol": "XAUUSD",
        "base_level": "1M",
        "status": "ok",
        "ok": True,
        "mode": "incremental",
        "high_level_engine_status": "published",
        "high_level_update_mode": "incremental",
        "higher_level_engine": "sidepath",
    }
    receipt = build_receipt(
        symbol="XAUUSD",
        base_level="1M",
        stub=STUB,
        result=result,
        merged_rows=rows,
        algorithm_revision=sidepath_algorithm_revision(),
        generation_revision="sha256:generation",
        manifest_revision="sha256:manifest",
        state_revision="sha256:state",
        publication_revision="sha256:publication",
        symbol_dir=symbol_dir,
        mt5_dir=mt5_dir,
        required_names=names,
    )
    receipt_path(symbol_dir, STUB).write_text(json.dumps(receipt), encoding="utf-8")
    return symbol_dir, mt5_dir, rows


def _probe(monkeypatch, rows):
    monkeypatch.setattr(sync_job, "fetch_mt5_klines_chunked", lambda *args, **kwargs: rows)


class _CaptureBrokerProbe:
    def __init__(self, rows):
        self.rows = rows
        self.calls = []
        self.last_timings = {}
        self.restart_count = 0

    def fetch_rows(
        self,
        symbol,
        base_level,
        start_dt,
        end_dt_exclusive,
        chunk_days,
        *,
        request_id,
        timeout_seconds,
    ):
        self.calls.append((symbol, base_level, start_dt, end_dt_exclusive, chunk_days))
        return self.rows


def test_exact_noop_does_not_load_large_cache_or_state(tmp_path, monkeypatch):
    symbol_dir, mt5_dir, rows = _fixture(tmp_path)
    _probe(monkeypatch, rows)
    monkeypatch.setattr(engine, "_load_json_if_exists", lambda *a, **k: (_ for _ in ()).throw(AssertionError("large cache read")))
    monkeypatch.setattr(engine, "_load_sidepath_state", lambda *a, **k: (_ for _ in ()).throw(AssertionError("state read")))
    result = engine._try_sync_receipt_noop(
        args={"higher_level_engine": "sidepath"}, symbol="XAUUSD", base_level="1M",
        symbol_dir=symbol_dir, mt5_dir=mt5_dir, legacy_stub=STUB,
    )
    assert result and result["high_level_engine_status"] == "cache_hit"
    timings = result["stage_timing"]
    assert {
        "sync_probe_load",
        "sync_probe_stats",
        "sync_probe_fetch",
        "sync_probe_fingerprint",
        "sync_receipt_finalize",
    } <= set(timings)
    assert all(isinstance(value, (int, float)) and value >= 0 for value in timings.values())


def test_direct_receipt_probe_uses_utc_boundaries(tmp_path, monkeypatch):
    symbol_dir, mt5_dir, rows = _fixture(tmp_path)
    monkeypatch.setattr(engine, "_parse_end_date", lambda _: datetime(2026, 1, 1, 0, 22, tzinfo=timezone.utc))
    captured = {}

    def _fetch(symbol, base_level, start_dt, end_dt_exclusive, chunk_days, **kwargs):
        captured["window"] = (start_dt, end_dt_exclusive)
        return rows

    monkeypatch.setattr(sync_job, "fetch_mt5_klines_chunked", _fetch)
    result = engine._try_sync_receipt_noop(
        args={"higher_level_engine": "sidepath"}, symbol="XAUUSD", base_level="1M",
        symbol_dir=symbol_dir, mt5_dir=mt5_dir, legacy_stub=STUB,
    )
    assert result and result["sync_receipt_fast_path"] is True
    start_dt, end_dt = captured["window"]
    assert start_dt.tzinfo is timezone.utc
    assert end_dt.tzinfo is timezone.utc
    assert start_dt == datetime(2026, 1, 1, 0, 1, tzinfo=timezone.utc)
    assert end_dt == datetime(2026, 1, 1, 0, 22, tzinfo=timezone.utc)


def test_broker_receipt_probe_preserves_utc_epoch_and_detects_changes(tmp_path, monkeypatch):
    symbol_dir, mt5_dir, rows = _fixture(tmp_path)
    monkeypatch.setattr(engine, "_parse_end_date", lambda _: datetime(2026, 1, 1, 0, 22, tzinfo=timezone.utc))
    broker_probe = _CaptureBrokerProbe(rows)
    args = {"higher_level_engine": "sidepath", "_fetch_client": broker_probe}

    result = engine._try_sync_receipt_noop(
        args=args, symbol="XAUUSD", base_level="1M",
        symbol_dir=symbol_dir, mt5_dir=mt5_dir, legacy_stub=STUB,
    )
    assert result and result["sync_receipt_fast_path"] is True
    _, _, start_dt, end_dt, _ = broker_probe.calls[-1]
    expected_start = datetime(2026, 1, 1, 0, 1, tzinfo=timezone.utc)
    expected_end = datetime(2026, 1, 1, 0, 22, tzinfo=timezone.utc)
    assert start_dt.tzinfo is None
    assert end_dt.tzinfo is None
    assert int(start_dt.timestamp()) == int(expected_start.timestamp())
    assert int(end_dt.timestamp()) == int(expected_end.timestamp())

    changed = [dict(row) for row in rows]
    changed[-2]["close"] = 999.0
    broker_probe.rows = changed
    assert engine._try_sync_receipt_noop(
        args=args, symbol="XAUUSD", base_level="1M",
        symbol_dir=symbol_dir, mt5_dir=mt5_dir, legacy_stub=STUB,
    ) is None

    appended = [dict(row) for row in rows]
    appended.append({"time": "2026-01-01 00:21:00", "open": 22.0, "close": 22.1})
    broker_probe.rows = appended
    assert engine._try_sync_receipt_noop(
        args=args, symbol="XAUUSD", base_level="1M",
        symbol_dir=symbol_dir, mt5_dir=mt5_dir, legacy_stub=STUB,
    ) is None


@pytest.mark.parametrize("use_broker", [False, True])
@pytest.mark.parametrize("resume_day", [1, 4])
def test_new_closed_bars_after_session_gap_reject_noop(tmp_path, monkeypatch, use_broker, resume_day):
    symbol_dir, mt5_dir, rows = _fixture(tmp_path)
    resumed = rows + [
        {"time": f"2026-01-{resume_day:02d} 06:00:00", "open": 30.0, "close": 31.0},
        {"time": f"2026-01-{resume_day:02d} 06:01:00", "open": 31.0, "close": 32.0},
    ]
    requested_end = datetime(2026, 1, resume_day, 6, 3, tzinfo=timezone.utc)
    monkeypatch.setattr(engine, "_parse_end_date", lambda _: requested_end)
    calls = []

    def fetch(symbol, base_level, start_dt, end_dt_exclusive, chunk_days, **kwargs):
        calls.append((start_dt, end_dt_exclusive, chunk_days))
        return [
            row for row in resumed
            if start_dt.timestamp() <= datetime.strptime(row["time"], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc).timestamp() < end_dt_exclusive.timestamp()
        ]

    args = {"higher_level_engine": "sidepath"}
    if use_broker:
        broker = _CaptureBrokerProbe([])
        broker.fetch_rows = fetch
        args["_fetch_client"] = broker
    else:
        monkeypatch.setattr(sync_job, "fetch_mt5_klines_chunked", fetch)
    assert engine._try_sync_receipt_noop(
        args=args, symbol="XAUUSD", base_level="1M",
        symbol_dir=symbol_dir, mt5_dir=mt5_dir, legacy_stub=STUB,
    ) is None
    assert len(calls) == 1
    start, end, chunk_days = calls[0]
    assert end.timestamp() == requested_end.timestamp()
    assert (end - start).total_seconds() < chunk_days * 86400


def test_probe_overlap_uses_timeframe_and_respects_requested_end():
    end = datetime(2026, 1, 4, 6, 3, tzinfo=timezone.utc)
    window = probe_window({"latest_closed_time": "2026-01-01 02:00:00"}, base_level="5M", end_dt_exclusive=end)
    assert window == (datetime(2026, 1, 1, 0, 30, tzinfo=timezone.utc), end)
    assert probe_window({"latest_closed_time": "2026-01-04 06:03:00"}, base_level="1M", end_dt_exclusive=end) is None

def test_tail_change_falls_through_normal_path(tmp_path, monkeypatch):
    symbol_dir, mt5_dir, rows = _fixture(tmp_path)
    changed = [dict(row) for row in rows]
    changed[-2]["close"] = 999.0
    _probe(monkeypatch, changed)
    assert engine._try_sync_receipt_noop(args={"higher_level_engine": "sidepath"}, symbol="XAUUSD", base_level="1M", symbol_dir=symbol_dir, mt5_dir=mt5_dir, legacy_stub=STUB) is None


def test_corrupt_receipt_falls_through(tmp_path, monkeypatch):
    symbol_dir, mt5_dir, rows = _fixture(tmp_path)
    receipt_path(symbol_dir, STUB).write_text("{broken", encoding="utf-8")
    _probe(monkeypatch, rows)
    assert engine._try_sync_receipt_noop(args={"higher_level_engine": "sidepath"}, symbol="XAUUSD", base_level="1M", symbol_dir=symbol_dir, mt5_dir=mt5_dir, legacy_stub=STUB) is None


@pytest.mark.parametrize("old_revision", [None, "chan-l1-bsp-history-all-families-current-nesting-l0-movement-v10"])
def test_bsp_rule_upgrade_rejects_sync_noop_before_fetch(tmp_path, monkeypatch, old_revision):
    symbol_dir, mt5_dir, _ = _fixture(tmp_path)
    path = receipt_path(symbol_dir, STUB)
    receipt = json.loads(path.read_text(encoding="utf-8"))
    if old_revision is None:
        receipt.pop("bsp_rules_revision")
    else:
        receipt["bsp_rules_revision"] = old_revision
    path.write_text(json.dumps(receipt), encoding="utf-8")
    monkeypatch.setattr(sync_job, "fetch_mt5_klines_chunked", lambda *a, **k: pytest.fail("stale signal receipt must fall through before fetch"))
    assert engine._try_sync_receipt_noop(
        args={"higher_level_engine": "sidepath"}, symbol="XAUUSD", base_level="1M",
        symbol_dir=symbol_dir, mt5_dir=mt5_dir, legacy_stub=STUB,
    ) is None


def test_probe_failure_falls_through(tmp_path, monkeypatch):
    symbol_dir, mt5_dir, _ = _fixture(tmp_path)
    monkeypatch.setattr(sync_job, "fetch_mt5_klines_chunked", lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("probe")))
    assert engine._try_sync_receipt_noop(args={"higher_level_engine": "sidepath"}, symbol="XAUUSD", base_level="1M", symbol_dir=symbol_dir, mt5_dir=mt5_dir, legacy_stub=STUB) is None


def test_open_tail_change_does_not_advance_closed_fingerprint(tmp_path, monkeypatch):
    symbol_dir, mt5_dir, rows = _fixture(tmp_path)
    changed = [dict(row) for row in rows]
    changed[-1]["close"] = 12345.0
    _probe(monkeypatch, changed)
    result = engine._try_sync_receipt_noop(args={"higher_level_engine": "sidepath"}, symbol="XAUUSD", base_level="1M", symbol_dir=symbol_dir, mt5_dir=mt5_dir, legacy_stub=STUB)
    assert result and result["sync_receipt_fast_path"] is True


def test_algorithm_change_falls_through(tmp_path, monkeypatch):
    symbol_dir, mt5_dir, rows = _fixture(tmp_path)
    payload = json.loads(receipt_path(symbol_dir, STUB).read_text())
    payload["algorithm_revision"] = "sha256:old"
    receipt_path(symbol_dir, STUB).write_text(json.dumps(payload), encoding="utf-8")
    _probe(monkeypatch, rows)
    assert engine._try_sync_receipt_noop(args={"higher_level_engine": "sidepath"}, symbol="XAUUSD", base_level="1M", symbol_dir=symbol_dir, mt5_dir=mt5_dir, legacy_stub=STUB) is None


def test_required_stat_change_falls_through(tmp_path, monkeypatch):
    symbol_dir, mt5_dir, rows = _fixture(tmp_path)
    (symbol_dir / f"{STUB}_L0_to_L4_manifest.json").write_text("changed", encoding="utf-8")
    _probe(monkeypatch, rows)
    assert engine._try_sync_receipt_noop(args={"higher_level_engine": "sidepath"}, symbol="XAUUSD", base_level="1M", symbol_dir=symbol_dir, mt5_dir=mt5_dir, legacy_stub=STUB) is None


def test_force_full_never_uses_receipt(tmp_path, monkeypatch):
    symbol_dir, mt5_dir, rows = _fixture(tmp_path)
    _probe(monkeypatch, rows)
    assert engine._try_sync_receipt_noop(args={"higher_level_engine": "sidepath", "_force_full": True}, symbol="XAUUSD", base_level="1M", symbol_dir=symbol_dir, mt5_dir=mt5_dir, legacy_stub=STUB) is None


def test_symbol_binding_falls_through(tmp_path, monkeypatch):
    symbol_dir, mt5_dir, rows = _fixture(tmp_path)
    _probe(monkeypatch, rows)
    assert engine._try_sync_receipt_noop(args={"higher_level_engine": "sidepath"}, symbol="EURUSD", base_level="1M", symbol_dir=symbol_dir, mt5_dir=mt5_dir, legacy_stub=STUB) is None


def test_timeframe_binding_falls_through(tmp_path, monkeypatch):
    symbol_dir, mt5_dir, rows = _fixture(tmp_path)
    _probe(monkeypatch, rows)
    assert engine._try_sync_receipt_noop(args={"higher_level_engine": "sidepath"}, symbol="XAUUSD", base_level="5M", symbol_dir=symbol_dir, mt5_dir=mt5_dir, legacy_stub=STUB) is None
