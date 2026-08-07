from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

import mt5_sync_engine as engine
from chan_recursive_engine.pipeline.same_level_delivery import sidepath_algorithm_revision
from mt5_sync_support import job as sync_job
from mt5_sync_support.sync_receipt import build_receipt, receipt_path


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
