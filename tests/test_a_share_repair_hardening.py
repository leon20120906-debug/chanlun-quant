from __future__ import annotations

import hashlib
import json
import os
import sys
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Mapping

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from _paths import add_project_paths  # noqa: E402

add_project_paths()

from a_share import repair_kline_cache as repair  # noqa: E402
from chan_recursive_engine.io import data_sources  # noqa: E402
from a_share.repair_kline_cache import (  # noqa: E402
    RepairError,
    apply_repair,
    authorize_source_run,
    build_repair_plan,
    canary_repair,
    dry_run_repair,
    recover_repair_journal,
)
from chan_recursive_engine.a_share.kline_cache import (  # noqa: E402
    KlineValidationError,
    decode_cache_payload_bytes,
    load_cached_klines,
    validate_kline_rows,
    write_cached_klines,
)
from a_share import run_daily_supervised as supervisor  # noqa: E402


def _row(ts: str = "2026-07-30 15:00:00", volume: float = 1.0) -> dict[str, object]:
    return {"time": ts, "open": 10.0, "high": 10.2, "low": 9.9, "close": 10.1, "volume": volume}


def _fixture(tmp_path: Path) -> tuple[dict[str, object], Path]:
    cache = tmp_path / "cache"
    for symbol in ("sh.600000", "sz.000001", "sz.000002"):
        write_cached_klines(cache, symbol, [_row()], base_level="5M", market="cn_sh_sz")
    source = tmp_path / "source"
    source.mkdir()
    (source / "manifest.json").write_text(json.dumps({"status": "FAILED"}), encoding="utf-8")
    (source / "scan_results.json").write_text(
        json.dumps(
            {
                "results": [
                    {"symbol": "sh.600000", "ok": False, "failure_code": "invalid_kline"},
                    {"symbol": "sz.000001", "ok": False, "failure_code": "invalid_kline"},
                    {"symbol": "sz.000002", "ok": True, "failure_code": "ok"},
                ]
            }
        ),
        encoding="utf-8",
    )
    plan = build_repair_plan(
        source,
        cache_root=cache,
        expected_count=2,
        expected_legacy_sentinel_count=0,
        expected_clean_prior_topup_count=2,
        strict_source=False,
    )
    return plan, cache


def _fetch_rows(**_: object) -> list[dict[str, object]]:
    return [_row("2026-07-30 14:55:00"), _row("2026-07-30 15:00:00")]


def test_authorized_overlap_audit_classifies_one_tick_and_volume_without_adoption() -> None:
    old = {
        "time": "2026-08-03 14:55:00",
        "open": 0.05,
        "high": 21.57,
        "low": 0.04,
        "close": 21.56,
        "volume": 12599,
    }
    fetched_overlap = {**old, "close": 21.55, "volume": 12600}
    fetched_tail = {**old, "time": "2026-08-03 15:00:00", "close": 21.55, "volume": 12600}
    summary = repair._collect_overlap_differences([old], [fetched_overlap, fetched_tail])
    assert summary["counts"]["price_ticks"] == 1
    assert summary["price_ticks"][0]["old"] == "21.56"
    assert summary["price_ticks"][0]["new"] == "21.55"
    assert summary["price_ticks"][0]["tick_delta"] == "1"
    assert summary["counts"]["real_volume"] == 1
    assert summary["real_volume"][0]["old"] == "12599"
    assert summary["real_volume"][0]["new"] == "12600"
    assert summary["counts"]["extra"] == 1

    old_view = {"validated_rows": [old], "canonical_rows": [old]}
    candidate = repair._merge_preserved_candidate_rows(
        old_view,
        [fetched_overlap, fetched_tail],
        base_level="5M",
        start_dt=datetime(2026, 8, 3, 9, 35),
        cutoff_dt=datetime(2026, 8, 3, 15, 0),
        min_rows=0,
        calendar=repair.TradingCalendar(str(repair.DEFAULT_CALENDAR)),
    )
    assert candidate[0]["close"] == 21.56
    assert candidate[0]["volume"] == 12599
    assert candidate[-1]["time"] == "2026-08-03 15:00:00"
    assert candidate[-1]["close"] == 21.55
    assert candidate[-1]["volume"] == 12600


def test_old_strict_policy_revision_fails_closed_before_source_access() -> None:
    plan = {
        "strict_source": True,
        "repair_policy": "preserve_authorized_overlap_v0",
        "repair_policy_revision": "preserve_authorized_overlap_v0",
        "candidate_merge_revision": "tail_only_after_authorized_overlap_v0",
        "plan_digest": "placeholder",
    }
    with pytest.raises(RepairError, match="policy revision is unsupported"):
        repair._validate_strict_canonical_roots(plan)


def test_shared_cache_decoder_has_one_bom_and_nonfinite_contract(tmp_path: Path) -> None:
    cache = tmp_path / "cache"
    path = write_cached_klines(cache, "sh.600000", [_row()], base_level="5M", market="cn_sh_sz")
    raw = path.read_bytes()
    path.write_bytes(b"\xef\xbb\xbf" + raw)
    assert len(load_cached_klines(cache, "sh.600000")) == 1
    with pytest.raises(KlineValidationError, match="non-finite"):
        decode_cache_payload_bytes(b'{"rows": [{"volume": Infinity}]}')
    with pytest.raises(KlineValidationError):
        decode_cache_payload_bytes(b"\xff\xfe{}")
    for value in (Decimal("1e-400"), "-1e-400"):
        with pytest.raises(KlineValidationError):
            validate_kline_rows([_row(volume=value)])


def test_tdx_provider_rejects_decimal_underflow_before_float_coercion(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(data_sources.TdxProviderDataError, match="tiny_nonzero"):
        data_sources._tdx_cn_numeric(
            Decimal("1e-400"), field="volume", symbol="sh.600000", row_index=0, allow_zero_sentinel=True
        )


def test_repair_path_overlap_rejects_staging_equal_cache(tmp_path: Path) -> None:
    source = tmp_path / "source"
    source.mkdir()
    (source / "manifest.json").write_text(json.dumps({"status": "FAILED"}), encoding="utf-8")
    (source / "scan_results.json").write_text(
        json.dumps({"results": [{"symbol": "sh.600000", "ok": False, "failure_code": "invalid_kline"}]}),
        encoding="utf-8",
    )
    cache = tmp_path / "cache"
    write_cached_klines(cache, "sh.600000", [_row()], base_level="5M", market="cn_sh_sz")
    with pytest.raises(RepairError, match="overlap"):
        build_repair_plan(
            source,
            cache_root=cache,
            expected_count=1,
            expected_legacy_sentinel_count=0,
            expected_clean_prior_topup_count=1,
            strict_source=False,
            staging_root=cache,
        )


def test_apply_interruption_is_rolled_back_from_prepared_journal(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    plan, cache = _fixture(tmp_path)
    monkeypatch.setattr(repair, "fetch_symbol_klines", _fetch_rows)
    staging = tmp_path / "staging"
    real_replace = repair.os.replace
    interrupted = {"value": False}

    def fail_active_swap(src: str | Path, dst: str | Path) -> None:
        if (
            Path(src).resolve().parent == (staging / "5M").resolve()
            and Path(dst).resolve().parent == (cache / "5M").resolve()
            and not interrupted["value"]
        ):
            interrupted["value"] = True
            raise OSError("simulated interruption")
        real_replace(src, dst)

    monkeypatch.setattr(repair.os, "replace", fail_active_swap)
    with pytest.raises(OSError, match="simulated interruption"):
        apply_repair(
            plan,
            manifest_path=tmp_path / "repair.json",
            staging_root=staging,
            quarantine_root=tmp_path / "quarantine",
            lock_path=tmp_path / "lock",
            start_dt=datetime(2026, 7, 30),
            end_dt_exclusive=datetime(2026, 7, 31),
            min_rows=2,
        )
    assert all((cache / "5M" / f).is_file() for f in ("sh_600000.json", "sz_000001.json"))
    journal = tmp_path / "a_share_kline_repair.journal.json"
    assert json.loads(journal.read_text(encoding="utf-8"))["status"] == "FAILED"


def test_manifest_write_failure_rolls_forward_on_startup_recovery(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    plan, _ = _fixture(tmp_path)
    monkeypatch.setattr(repair, "fetch_symbol_klines", _fetch_rows)
    original_atomic = repair._atomic_json
    failed = {"value": False}

    def fail_manifest(path: Path, payload: dict[str, object]) -> None:
        if Path(path).name == "repair.json" and not failed["value"]:
            failed["value"] = True
            raise OSError("manifest write interrupted")
        original_atomic(path, payload)

    monkeypatch.setattr(repair, "_atomic_json", fail_manifest)
    with pytest.raises(OSError, match="manifest write interrupted"):
        apply_repair(
            plan,
            manifest_path=tmp_path / "repair.json",
            staging_root=tmp_path / "staging",
            quarantine_root=tmp_path / "quarantine",
            lock_path=tmp_path / "lock",
            start_dt=datetime(2026, 7, 30),
            end_dt_exclusive=datetime(2026, 7, 31),
            min_rows=2,
        )
    monkeypatch.setattr(repair, "_atomic_json", original_atomic)
    journal = tmp_path / "a_share_kline_repair.journal.json"
    assert recover_repair_journal(journal, lock_path=tmp_path / "lock")["status"] == "COMMITTED"
    assert json.loads((tmp_path / "repair.json").read_text(encoding="utf-8"))["status"] == "APPLIED"


def test_applied_idempotence_rejects_missing_active_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    plan, cache = _fixture(tmp_path)
    monkeypatch.setattr(repair, "fetch_symbol_klines", _fetch_rows)
    apply_repair(
        plan,
        manifest_path=tmp_path / "repair.json",
        staging_root=tmp_path / "staging",
        quarantine_root=tmp_path / "quarantine",
        lock_path=tmp_path / "lock",
        start_dt=datetime(2026, 7, 30),
        end_dt_exclusive=datetime(2026, 7, 31),
        min_rows=2,
    )
    (cache / "5M" / "sh_600000.json").unlink()
    with pytest.raises(RepairError, match="missing"):
        apply_repair(
            plan,
            manifest_path=tmp_path / "repair.json",
            staging_root=tmp_path / "staging",
            quarantine_root=tmp_path / "quarantine",
            lock_path=tmp_path / "lock",
            start_dt=datetime(2026, 7, 30),
            end_dt_exclusive=datetime(2026, 7, 31),
            min_rows=2,
        )


def test_authorize_source_requires_terminal_chain_and_exact_counts(tmp_path: Path) -> None:
    run = tmp_path / "run"
    run.mkdir()
    rows = [
        {"symbol": "sh.600000", "ok": False, "failure_code": "invalid_kline", "failure_class": "deterministic"},
        {"symbol": "sz.000001", "ok": True, "failure_code": "ok"},
    ]
    inventory = [
        {"path": "sh_600000.json", "size": 1, "sha256": "a" * 64},
    ]
    digest = hashlib.sha256(repair._canonical_json(inventory).encode("utf-8")).hexdigest()
    (run / "manifest.json").write_text(
        json.dumps(
            {
                "schema_version": "a_share_production_run_manifest_v3",
                "run_id": "run-1",
                "trade_date": "2026-07-30",
                "status": "FAILED_COVERAGE",
                "ok": False,
                "preflight": {"self_inventory": {"files": inventory, "digest": digest}},
            }
        ),
        encoding="utf-8",
    )
    (run / "scan_results.json").write_text(json.dumps({"results": rows}), encoding="utf-8")
    (run / "child_error.json").write_text(
        json.dumps({"schema_version": "a_share_production_run_manifest_v3", "run_id": "run-1", "trade_date": "2026-07-30", "ok": False}),
        encoding="utf-8",
    )
    (run / "blocked_scan_diagnostics.json").write_text(
        json.dumps({"schema_version": "a_share_daily_blocked_scan_v1", "trade_date": "2026-07-30", "summary": {"publishable": False, "coverage_gate": {"passed": False}}}),
        encoding="utf-8",
    )
    with pytest.raises(RepairError, match="coverage counts"):
        authorize_source_run(
            run,
            expected_universe_count=3,
            expected_success_count=1,
            expected_failure_count=2,
            expected_invalid_kline_count=1,
            expected_other_failure_count=1,
        )


def test_cache_preflight_happens_before_any_ledger_recovery_side_effect(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    universe = tmp_path / "universe.csv"
    universe.write_text("symbol,name\nsh.600000,A\n", encoding="utf-8")
    cache = tmp_path / "cache" / "5M"
    cache.mkdir(parents=True)
    # Invalid JSON is enough to fail cache-only preflight; no ledger file is
    # allowed to be opened/created before this point.
    (cache / "sh_600000.json").write_text('{"rows": [{"volume": Infinity}]}', encoding="utf-8")
    config = tmp_path / "config.json"
    config.write_text("{}", encoding="utf-8")
    rust_bin = tmp_path / "seg_runner.exe"
    rust_bin.write_bytes(b"fixture")
    child = tmp_path / "child.py"
    child.write_text("pass\n", encoding="utf-8")
    args = supervisor._parse_args(
        [
            "--trade-date", "2026-08-03",
            "--calendar", str(ROOT / "rust_core/config/a_share_trading_calendar_2026.json"),
            "--runtime-root", str(tmp_path / "runtime"),
            "--state-root", str(tmp_path / "state"),
            "--universe-csv", str(universe),
            "--cache-root", str(tmp_path / "cache"),
            "--expected-stock-count", "1",
            "--config", str(config),
            "--rust-bin", str(rust_bin),
            "--child-script", str(child),
            "--no-send",
        ]
    )
    monkeypatch.setattr(supervisor, "_recover_historical_ledger_failures", lambda args: (_ for _ in ()).throw(AssertionError("ledger recovery touched")))
    monkeypatch.setattr(supervisor, "_recover_historical_ledger_successes", lambda args: (_ for _ in ()).throw(AssertionError("ledger recovery touched")))
    assert supervisor.run_supervised(args) == 2
    assert not (tmp_path / "state" / "historical_ledger.sqlite").exists()
    manifests = list((tmp_path / "runtime").rglob("manifest.json"))
    assert manifests
    terminal = json.loads(manifests[0].read_text(encoding="utf-8"))
    sidecar = Path(str(terminal["cache_preflight"]))
    assert sidecar.is_file()
    assert terminal["cache_preflight_sha256"] == hashlib.sha256(sidecar.read_bytes()).hexdigest()
    assert json.loads(sidecar.read_text(encoding="utf-8"))["passed"] is False


def test_failed_child_nonzero_terminal_requires_explicit_coverage_binding(tmp_path: Path) -> None:
    run = tmp_path / "run"
    run.mkdir()
    rows = [
        {"symbol": "sh.600000", "ok": False, "failure_code": "invalid_kline", "failure_class": "deterministic"},
        {"symbol": "sz.000001", "ok": True, "failure_code": "ok"},
    ]
    inventory = [
        {"path": "sh_600000.json", "size": 1, "sha256": "a" * 64},
        {"path": "sz_000001.json", "size": 1, "sha256": "b" * 64},
    ]
    inventory_digest = hashlib.sha256(repair._canonical_json(inventory).encode("utf-8")).hexdigest()
    child = {
        "schema_version": "a_share_production_run_manifest_v3",
        "run_id": "run-1",
        "trade_date": "2026-07-30",
        "ok": False,
        "coverage_gate": {"passed": False},
        "counts": {
            "universe_count": 2,
            "success_count": 1,
            "failure_count": 1,
            "invalid_kline_count": 1,
            "other_failure_count": 0,
        },
    }
    blocked = {
        "schema_version": "a_share_daily_blocked_scan_v1",
        "run_id": "run-1",
        "trade_date": "2026-07-30",
        "summary": {"publishable": False, "coverage_gate": {"passed": False}},
    }
    (run / "child_error.json").write_text(json.dumps(child), encoding="utf-8")
    (run / "blocked_scan_diagnostics.json").write_text(json.dumps(blocked), encoding="utf-8")
    (run / "scan_results.json").write_text(json.dumps({"results": rows}), encoding="utf-8")
    manifest = {
        "schema_version": "a_share_production_run_manifest_v3",
        "run_id": "run-1",
        "trade_date": "2026-07-30",
        "status": "FAILED",
        "reason": "child_nonzero_exit",
        "ok": False,
        "preflight": {"self_inventory": {"files": inventory, "digest": inventory_digest}},
    }
    (run / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    authorized = authorize_source_run(
        run,
        expected_universe_count=2,
        expected_success_count=1,
        expected_failure_count=1,
        expected_invalid_kline_count=1,
        expected_other_failure_count=0,
    )
    assert authorized["status"] == "FAILED"
    child.pop("coverage_gate")
    (run / "child_error.json").write_text(json.dumps(child), encoding="utf-8")
    with pytest.raises(RepairError, match="coverage gate"):
        authorize_source_run(
            run,
            expected_universe_count=2,
            expected_success_count=1,
            expected_failure_count=1,
            expected_invalid_kline_count=1,
            expected_other_failure_count=0,
        )


def test_strict_dry_run_binds_state_journal_calendar_and_canary_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cache = tmp_path / "cache"
    source = tmp_path / "source"
    source.mkdir()
    path = write_cached_klines(cache, "sh.600000", [_row()], base_level="5M", market="cn_sh_sz")
    for name in ("manifest.json", "child_error.json", "blocked_scan_diagnostics.json", "scan_results.json"):
        (source / name).write_text("{}", encoding="utf-8")
    source_sha = {"sh.600000": hashlib.sha256(path.read_bytes()).hexdigest()}
    auth = {
        "manifest_path": str(source / "manifest.json"),
        "manifest_sha256": "a" * 64,
        "child_error_path": str(source / "child_error.json"),
        "child_error_sha256": "b" * 64,
        "blocked_diagnostics_path": str(source / "blocked_scan_diagnostics.json"),
        "blocked_diagnostics_sha256": "c" * 64,
        "scan_results_path": str(source / "scan_results.json"),
        "scan_results_sha256": "d" * 64,
        "run_id": "run-1",
        "trade_date": "2026-07-30",
        "status": "FAILED",
        "counts": {"invalid_kline_count": 1},
        "inventory_digest": "e" * 64,
        "source_sha_by_symbol": source_sha,
    }
    monkeypatch.setattr(repair, "authorize_source_run", lambda *_args, **_kwargs: dict(auth))
    monkeypatch.setattr(
        repair,
        "select_invalid_kline_targets",
        lambda *_args, **_kwargs: [{"symbol": "sh.600000", "failure_code": "invalid_kline", "failure_class": "deterministic", "reason": ""}],
    )
    plan = build_repair_plan(
        source,
        cache_root=cache,
        state_root=tmp_path / "state",
        expected_count=1,
        expected_legacy_sentinel_count=0,
        expected_clean_prior_topup_count=1,
        strict_source=True,
        min_rows=1,
    )
    dry = dry_run_repair(plan, manifest_path=tmp_path / "state" / "a_share_kline_repair.json")
    saved = json.loads((tmp_path / "state" / "a_share_kline_repair.plan.json").read_text(encoding="utf-8"))
    assert dry["status"] == "DRY_RUN"
    assert saved["strict_source"] is True
    assert saved["journal_path"] == str((tmp_path / "state" / "a_share_kline_repair.journal.json").resolve())
    assert saved["calendar_sha256"]
    assert saved["canary_receipt_path"].endswith(".canary.receipt.json")
    with pytest.raises(RepairError, match="successful canary receipt"):
        repair._validate_canary_receipt(saved)


def test_failed_terminal_recomputes_complete_blocked_results_without_child_fields(tmp_path: Path) -> None:
    """The production FAILED contract is bound by blocked results, not child prose."""

    run = tmp_path / "run"
    run.mkdir()
    rows = [
        {"symbol": "sh.600000", "ok": False, "failure_code": "invalid_kline", "failure_class": "deterministic"},
        {"symbol": "sz.000001", "ok": True, "failure_code": "ok"},
    ]
    inventory = [
        {"path": "sh_600000.json", "size": 1, "sha256": "a" * 64},
        {"path": "sz_000001.json", "size": 1, "sha256": "b" * 64},
    ]
    digest = hashlib.sha256(repair._canonical_json(inventory).encode("utf-8")).hexdigest()
    (run / "child_error.json").write_text(
        json.dumps({"schema_version": "a_share_production_run_manifest_v3", "run_id": "r", "trade_date": "2026-07-30", "ok": False}),
        encoding="utf-8",
    )
    (run / "blocked_scan_diagnostics.json").write_text(
        json.dumps({
            "schema_version": "a_share_daily_blocked_scan_v1",
            "run_id": "r",
            "trade_date": "2026-07-30",
            "summary": {"publishable": False, "coverage_gate": {"passed": False}},
            "results": rows,
        }),
        encoding="utf-8",
    )
    # A stale independent scan result must not become the authority.
    (run / "scan_results.json").write_text(json.dumps({"results": rows}), encoding="utf-8")
    (run / "manifest.json").write_text(
        json.dumps({
            "schema_version": "a_share_production_run_manifest_v3",
            "run_id": "r",
            "trade_date": "2026-07-30",
            "status": "FAILED",
            "reason": "child_nonzero_exit",
            "ok": False,
            "terminal_artifacts": {
                "child_error_path": "child_error.json",
                "blocked_diagnostics_path": "blocked_scan_diagnostics.json",
            },
            "preflight": {"self_inventory": {"files": inventory, "digest": digest}},
        }),
        encoding="utf-8",
    )
    authorized = authorize_source_run(
        run,
        expected_universe_count=2,
        expected_success_count=1,
        expected_failure_count=1,
        expected_invalid_kline_count=1,
        expected_other_failure_count=0,
        expected_severe_failure_count=0,
    )
    assert authorized["counts"] == {
        "universe_count": 2,
        "success_count": 1,
        "failure_count": 1,
        "invalid_kline_count": 1,
        "other_failure_count": 0,
    }


def test_authorize_rejects_child_error_outside_blocked_sibling_directory(tmp_path: Path) -> None:
    run = tmp_path / "run"
    nested = run / "child"
    nested.mkdir(parents=True)
    (nested / "child_error.json").write_text(
        json.dumps({"schema_version": "a_share_production_run_manifest_v3", "run_id": "r", "trade_date": "2026-07-30", "ok": False}),
        encoding="utf-8",
    )
    blocked = {
        "schema_version": "a_share_daily_blocked_scan_v1",
        "run_id": "r",
        "trade_date": "2026-07-30",
        "summary": {"publishable": False, "coverage_gate": {"passed": False}},
        "results": [],
    }
    (run / "blocked_scan_diagnostics.json").write_text(json.dumps(blocked), encoding="utf-8")
    (run / "manifest.json").write_text(
        json.dumps({
            "schema_version": "a_share_production_run_manifest_v3",
            "run_id": "r",
            "trade_date": "2026-07-30",
            "status": "FAILED",
            "reason": "child_nonzero_exit",
            "ok": False,
            "terminal_artifacts": {"child_error_path": "child/child_error.json", "blocked_diagnostics_path": "blocked_scan_diagnostics.json"},
            "preflight": {"self_inventory": {"files": [], "digest": ""}},
        }),
        encoding="utf-8",
    )
    with pytest.raises(RepairError, match="sibling artifacts"):
        authorize_source_run(run, expected_universe_count=0, expected_success_count=0, expected_failure_count=0, expected_invalid_kline_count=0, expected_other_failure_count=0, expected_severe_failure_count=0)


def test_strict_replacement_requires_source_trade_date_close(tmp_path: Path) -> None:
    calendar = repair.TradingCalendar(str(ROOT / "rust_core/config/a_share_trading_calendar_2026.json"))
    with pytest.raises(RepairError, match="last canonical datetime"):
        repair._strict_replacement_rows(
            [_row("2026-07-30 14:55:00")],
            base_level="5M",
            start_dt=datetime(2026, 7, 30),
            end_dt_exclusive=datetime(2026, 7, 30, 15, 5),
            min_rows=1,
            cutoff_dt=datetime(2026, 7, 30, 15, 0),
            calendar=calendar,
        )


def test_20260803_strict_dry_run_recomputes_5018_blocked_rows(tmp_path: Path) -> None:
    """Real-size terminal evidence can produce a temp-output strict plan."""

    cache = tmp_path / "cache"
    source = tmp_path / "source"
    source.mkdir()
    symbols = [f"sh.{600000 + index:06d}" for index in range(381)]
    inventory: list[dict[str, object]] = []
    for index, symbol in enumerate(symbols):
        path = repair.cache_path_for_symbol(cache, symbol, "5M")
        path.parent.mkdir(parents=True, exist_ok=True)
        volume = repair.TDX_CN_ZERO_SENTINEL if index < 373 else 1.0
        cache_rows = [_row("2026-08-03 15:00:00", volume=volume)]
        if index < 19:
            cache_rows = [
                _row("2026-08-03 11:30:00", volume=volume),
                _row("2026-08-03 13:00:00", volume=volume),
                _row("2026-08-03 13:05:00", volume=volume),
                _row("2026-08-03 15:00:00", volume=volume),
            ]
        payload = {
            "symbol": symbol,
            "base_level": "5M",
            "bar_time_semantics": "end",
            "market": "cn_sh_sz",
            "row_count": len(cache_rows),
            "actual_range": {"start": cache_rows[0]["time"], "end": cache_rows[-1]["time"]},
            "rows": cache_rows,
        }
        path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        raw = path.read_bytes()
        inventory.append({"path": path.name, "size": len(raw), "sha256": hashlib.sha256(raw).hexdigest()})
    # Fill the authoritative 5,018-symbol inventory with positive-size,
    # deterministic non-target entries.  Only invalid targets need match the
    # active cache SHA; the remaining source files are not repair inputs.
    for index in range(5018 - len(inventory)):
        inventory.append({"path": f"universe_{index:04d}.json", "size": 1, "sha256": f"{index + 1:064x}"})
    rows: list[dict[str, object]] = [
        {"symbol": symbol, "ok": False, "failure_code": "invalid_kline", "failure_class": "deterministic"}
        for symbol in symbols
    ]
    rows.extend(
        {"symbol": f"sh.{700000 + index:06d}", "ok": True, "failure_code": "ok"}
        for index in range(4635)
    )
    rows.extend(
        {"symbol": f"sh.{800000 + index:06d}", "ok": False, "failure_code": "provider_error", "failure_class": "deterministic", "severe": True}
        for index in range(2)
    )
    blocked = {
        "schema_version": "a_share_daily_blocked_scan_v1",
        "run_id": "20260803-run",
        "trade_date": "2026-08-03",
        "summary": {"publishable": False, "coverage_gate": {"passed": False}},
        "results": rows,
    }
    (source / "blocked_scan_diagnostics.json").write_text(json.dumps(blocked), encoding="utf-8")
    (source / "child_error.json").write_text(
        json.dumps({"schema_version": "a_share_production_run_manifest_v3", "run_id": "20260803-run", "trade_date": "2026-08-03", "ok": False}),
        encoding="utf-8",
    )
    inventory_digest = hashlib.sha256(repair._canonical_json(inventory).encode("utf-8")).hexdigest()
    (source / "manifest.json").write_text(
        json.dumps({
            "schema_version": "a_share_production_run_manifest_v3",
            "run_id": "20260803-run",
            "trade_date": "2026-08-03",
            "status": "FAILED",
            "reason": "child_nonzero_exit",
            "ok": False,
            "terminal_artifacts": {"child_error_path": "child_error.json", "blocked_diagnostics_path": "blocked_scan_diagnostics.json"},
            "preflight": {"self_inventory": {"files": inventory, "digest": inventory_digest}},
        }),
        encoding="utf-8",
    )
    plan = repair.build_repair_plan(
        source,
        cache_root=cache,
        state_root=tmp_path / "state",
        expected_count=381,
        expected_legacy_sentinel_count=373,
        expected_clean_prior_topup_count=8,
        strict_source=True,
        min_rows=1,
    )
    dry = repair.dry_run_repair(plan, manifest_path=tmp_path / "state" / "a_share_kline_repair.json")
    saved = json.loads((tmp_path / "state" / "a_share_kline_repair.plan.json").read_text(encoding="utf-8"))
    assert dry["status"] == "DRY_RUN"
    assert saved["target_count"] == 381
    assert saved["source_authorized_target_count"] == 381
    assert saved["source_authorized_count"] == 381
    assert saved["apply_target_count"] == 373
    assert saved["deferred_clean_target_count"] == 8
    assert len(saved["apply_targets"]) == 373
    assert len(saved["deferred_clean_targets"]) == 8
    assert saved["classification_counts"] == {"legacy_sentinel": 373, "clean_prior_topup": 8}
    assert saved["source_authorization"]["counts"] == {
        "universe_count": 5018,
        "success_count": 4635,
        "failure_count": 383,
        "invalid_kline_count": 381,
        "other_failure_count": 2,
    }
    assert saved["source_authorization"]["severe_failure_count"] == 2
    assert saved["removed_legacy_13_00"]["file_count"] == 19
    assert saved["removed_legacy_13_00"]["row_count"] == 19


def test_offline_sentinel_repair_preserves_last_available_bar_and_skips_clean_topup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cache = tmp_path / "cache"
    sentinel_symbol = "sh.600000"
    clean_symbol = "sz.000001"
    sentinel_path = repair.cache_path_for_symbol(cache, sentinel_symbol, "5M")
    sentinel_path.parent.mkdir(parents=True, exist_ok=True)
    sentinel_rows = [_row("2026-07-30 14:55:00", volume=repair.TDX_CN_ZERO_SENTINEL)]
    sentinel_payload = {
        "symbol": sentinel_symbol,
        "base_level": "5M",
        "bar_time_semantics": "end",
        "market": "cn_sh_sz",
        "row_count": 1,
        "actual_range": {"start": sentinel_rows[0]["time"], "end": sentinel_rows[0]["time"]},
        "rows": sentinel_rows,
    }
    sentinel_path.write_text(json.dumps(sentinel_payload), encoding="utf-8")
    clean_path = write_cached_klines(cache, clean_symbol, [_row("2026-07-30 15:00:00")], base_level="5M", market="cn_sh_sz")
    original_sentinel_sha = hashlib.sha256(sentinel_path.read_bytes()).hexdigest()
    original_clean_sha = hashlib.sha256(clean_path.read_bytes()).hexdigest()
    source = tmp_path / "source"
    source.mkdir()
    (source / "manifest.json").write_text(json.dumps({"status": "FAILED"}), encoding="utf-8")
    (source / "scan_results.json").write_text(
        json.dumps({"results": [
            {"symbol": sentinel_symbol, "ok": False, "failure_code": "invalid_kline"},
            {"symbol": clean_symbol, "ok": False, "failure_code": "invalid_kline"},
        ]}),
        encoding="utf-8",
    )
    plan = build_repair_plan(
        source,
        cache_root=cache,
        expected_count=2,
        expected_legacy_sentinel_count=1,
        expected_clean_prior_topup_count=1,
        strict_source=False,
        min_rows=1,
    )
    plan.update({
        "offline_repair": True,
        "plan_path": str(tmp_path / "repair.plan.json"),
        "canary_receipt_path": str(tmp_path / "repair.canary.receipt.json"),
        "canary_audit_path": str(tmp_path / "repair.canary.audit.json"),
        "calendar_path": str(repair.DEFAULT_CALENDAR),
        "calendar_sha256": hashlib.sha256(repair.DEFAULT_CALENDAR.read_bytes()).hexdigest(),
        "window": {
            "trade_date": "2026-07-30",
            "start_dt": "2026-07-30T00:00:00",
            "cutoff_dt": "2026-07-30T15:00:00",
            "end_dt_exclusive": "2026-07-30T15:05:00",
        },
    })
    plan["plan_digest"] = repair._plan_digest(plan)
    monkeypatch.setattr(repair, "fetch_symbol_klines", lambda **_: (_ for _ in ()).throw(AssertionError("network called")))
    receipt = repair._canary_repair_locked(plan)
    assert receipt["network_called"] is False
    assert receipt["apply_target_count"] == 1
    assert receipt["deferred_clean_target_count"] == 1
    by_symbol = {item["symbol"]: item for item in receipt["targets"]}
    sentinel_record = by_symbol[sentinel_symbol]
    clean_record = by_symbol[clean_symbol]
    assert sentinel_record["status"] == "validated"
    assert sentinel_record["last_dt"] == "2026-07-30T14:55:00"
    assert clean_record["status"] == "no_mutation_required"
    assert clean_record["staged_path"] == ""
    assert hashlib.sha256(clean_path.read_bytes()).hexdigest() == clean_record["original_sha256"]
    staged_rows = load_cached_klines(
        Path(sentinel_record["staged_path"]).parents[1], sentinel_symbol, "5M", bar_time_semantics="end", market="cn_sh_sz"
    )
    assert staged_rows[0]["volume"] == 0
    assert staged_rows[0]["open"] == sentinel_rows[0]["open"]
    assert staged_rows[0]["close"] == sentinel_rows[0]["close"]
    applied = apply_repair(
        plan,
        manifest_path=tmp_path / "apply.json",
        staging_root=tmp_path / "apply-staging",
        quarantine_root=tmp_path / "apply-quarantine",
        lock_path=tmp_path / "apply.lock",
        start_dt=datetime(2026, 7, 30),
        end_dt_exclusive=datetime(2026, 7, 30, 15, 5),
        min_rows=1,
    )
    assert applied["status"] == "APPLIED"
    assert applied["network_called"] is False
    assert sum(not item.get("no_mutation_required") for item in applied["targets"]) == 1
    assert sum(item.get("no_mutation_required") for item in applied["targets"]) == 1
    assert load_cached_klines(cache, sentinel_symbol, "5M")[0]["volume"] == 0
    assert hashlib.sha256(clean_path.read_bytes()).hexdigest() == clean_record["original_sha256"]

    rolled_back = repair.rollback_repair(tmp_path / "apply.json", lock_path=tmp_path / "apply.lock")
    assert rolled_back["status"] == "ROLLED_BACK"
    assert len(rolled_back["targets"]) == 2
    rolled_back_by_symbol = {item["symbol"]: item for item in rolled_back["targets"]}
    assert "rollback_sha256" in rolled_back_by_symbol[sentinel_symbol]
    assert "rollback_sha256" not in rolled_back_by_symbol[clean_symbol]
    assert hashlib.sha256(sentinel_path.read_bytes()).hexdigest() == original_sentinel_sha
    assert hashlib.sha256(clean_path.read_bytes()).hexdigest() == original_clean_sha

    applied_again = apply_repair(
        plan,
        manifest_path=tmp_path / "apply-again.json",
        staging_root=tmp_path / "apply-staging-again",
        quarantine_root=tmp_path / "apply-quarantine-again",
        lock_path=tmp_path / "apply-again.lock",
        start_dt=datetime(2026, 7, 30),
        end_dt_exclusive=datetime(2026, 7, 30, 15, 5),
        min_rows=1,
    )
    assert applied_again["status"] == "APPLIED"
    rollback_roots = repair._validate_non_overlapping_paths({
        "cache_root": cache,
        "staging_root": tmp_path / "rollback-staging",
        "quarantine_root": tmp_path / "apply-quarantine-again",
        "manifest_path": tmp_path / "apply-again.json",
        "journal_path": tmp_path / "rollback.journal.json",
        "lock_path": tmp_path / "rollback.lock",
    })
    rollback_journal = repair._new_rollback_journal(
        applied_again,
        manifest_path=rollback_roots["manifest_path"],
        roots=rollback_roots,
    )
    rollback_journal = repair._save_journal(
        rollback_roots["journal_path"],
        rollback_journal,
        phase="PREPARED",
        status="PREPARED",
    )
    rollback_record = rollback_journal["targets"][0]
    rollback_active = Path(rollback_record["cache_path"])
    rollback_tmp = Path(rollback_record["rollback_tmp_path"])
    rollback_tmp.parent.mkdir(parents=True, exist_ok=True)
    repair._safe_replace(
        rollback_active,
        rollback_tmp,
        expected_sha=rollback_record["replacement_sha256"],
        destination_root=rollback_tmp.parent,
        label="test interrupted rollback move",
    )
    rollback_record["phase"] = "ACTIVE_MOVED"
    repair._save_journal(
        rollback_roots["journal_path"],
        {**rollback_journal, "targets": rollback_journal["targets"]},
        phase="IN_PROGRESS",
        status="IN_PROGRESS",
    )
    recovered = recover_repair_journal(
        rollback_roots["journal_path"],
        lock_path=rollback_roots["lock_path"],
    )
    assert recovered is not None and recovered["status"] == "COMMITTED"
    recovered_manifest = json.loads((tmp_path / "apply-again.json").read_text(encoding="utf-8"))
    assert recovered_manifest["status"] == "ROLLED_BACK"
    assert len(recovered_manifest["targets"]) == 2
    assert hashlib.sha256(sentinel_path.read_bytes()).hexdigest() == original_sentinel_sha
    assert hashlib.sha256(clean_path.read_bytes()).hexdigest() == original_clean_sha


def test_v4_strict_plan_without_offline_flag_fails_before_source_access(monkeypatch: pytest.MonkeyPatch) -> None:
    plan = {
        "schema_version": repair.REPAIR_PLAN_SCHEMA_VERSION,
        "strict_source": True,
        "repair_policy": repair.REPAIR_POLICY,
        "repair_policy_revision": repair.REPAIR_POLICY_REVISION,
        "candidate_merge_revision": repair.REPAIR_CANDIDATE_MERGE_REVISION,
        "offline_repair": False,
    }
    plan["plan_digest"] = repair._plan_digest(plan)
    monkeypatch.setattr(
        repair,
        "_reauthorize_source_for_plan",
        lambda _plan: (_ for _ in ()).throw(AssertionError("source access occurred")),
    )
    with pytest.raises(RepairError, match="offline_repair=true"):
        repair._validate_strict_apply_plan(plan, check_live_targets=False)


def test_strict_internal_api_rejects_arbitrary_transaction_roots(tmp_path: Path) -> None:
    plan = {
        "repair_policy": repair.REPAIR_POLICY,
        "repair_policy_revision": repair.REPAIR_POLICY_REVISION,
        "candidate_merge_revision": repair.REPAIR_CANDIDATE_MERGE_REVISION,
        "roots": {
            "cache_root": str(tmp_path / "cache"),
            "staging_root": str(tmp_path / "staging"),
            "quarantine_root": str(tmp_path / "quarantine"),
            "manifest_path": str(tmp_path / "manifest.json"),
            "journal_path": str(tmp_path / "journal.json"),
            "lock_path": str(tmp_path / "lock"),
        },
        "cache_root": str(tmp_path / "cache"),
        "staging_root": str(tmp_path / "staging"),
        "quarantine_root": str(tmp_path / "quarantine"),
        "manifest_path": str(tmp_path / "manifest.json"),
        "journal_path": str(tmp_path / "journal.json"),
        "lock_path": str(tmp_path / "lock"),
        "state_root": str(tmp_path / "state"),
        "source_run": str(tmp_path / "source"),
        "calendar_path": str(repair.DEFAULT_CALENDAR),
        "calendar_sha256": hashlib.sha256(repair.DEFAULT_CALENDAR.read_bytes()).hexdigest(),
        "plan_path": str(repair.CLI_CANONICAL_PLAN),
        "canary_receipt_path": str(repair.CLI_CANONICAL_CANARY_RECEIPT),
        "canary_audit_path": str(repair.CLI_CANONICAL_CANARY_AUDIT),
        "audit_path": str(repair.CLI_CANONICAL_APPLY_AUDIT),
    }
    with pytest.raises(RepairError, match="root is not canonical"):
        repair._validate_strict_canonical_roots(plan)


def test_non_strict_applied_manifest_rejects_different_plan_digest(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    plan, _cache = _fixture(tmp_path)
    monkeypatch.setattr(repair, "fetch_symbol_klines", _fetch_rows)
    roots = {
        "manifest_path": tmp_path / "repair.json",
        "staging_root": tmp_path / "staging",
        "quarantine_root": tmp_path / "quarantine",
        "lock_path": tmp_path / "lock",
    }
    apply_repair(
        plan,
        **roots,
        start_dt=datetime(2026, 7, 30),
        end_dt_exclusive=datetime(2026, 7, 31),
        min_rows=2,
    )
    changed = dict(plan)
    changed["targets"] = [dict(item) for item in plan["targets"]]
    changed["targets"][0]["reason"] = "tampered"
    changed["plan_digest"] = repair._plan_digest(changed)
    with pytest.raises(RepairError, match="plan_digest"):
        apply_repair(
            changed,
            **roots,
            start_dt=datetime(2026, 7, 30),
            end_dt_exclusive=datetime(2026, 7, 31),
            min_rows=2,
        )


def test_strict_canary_rejects_external_receipt_override(tmp_path: Path) -> None:
    plan = {"strict_source": True}
    plan["plan_digest"] = repair._plan_digest(plan)
    with pytest.raises(RepairError, match="receipt_path override"):
        repair.canary_repair(plan, receipt_path=tmp_path / "external.receipt.json")


def test_strict_production_rejects_custom_fetchers_before_any_source_access(tmp_path: Path) -> None:
    plan = {"strict_source": True}
    plan["plan_digest"] = repair._plan_digest(plan)
    fetcher = lambda **_: []
    with pytest.raises(RepairError, match="strict production canary forbids custom fetcher"):
        repair.canary_repair(plan, fetcher=fetcher)
    with pytest.raises(RepairError, match="strict production apply forbids custom fetcher"):
        apply_repair(
            plan,
            manifest_path=tmp_path / "manifest.json",
            staging_root=tmp_path / "staging",
            quarantine_root=tmp_path / "quarantine",
            lock_path=tmp_path / "lock",
            start_dt=datetime(2026, 8, 3),
            end_dt_exclusive=datetime(2026, 8, 3, 15, 5),
            fetcher=fetcher,
        )


def test_strict_tdx_evidence_requires_bound_normalized_event() -> None:
    start_dt = datetime(2026, 8, 3, 9, 30)
    cutoff_dt = datetime(2026, 8, 3, 15, 0)
    end_dt = datetime(2026, 8, 3, 15, 5)
    event = {
        "symbol": "sh.600000",
        "endpoint": "1.2.3.4:7709",
        "attempt": 2,
        "page": "normalized",
        "range": {"start_dt": start_dt.isoformat(), "end_dt_exclusive": end_dt.isoformat()},
        "requested_range": {"start_dt": start_dt.isoformat(), "end_dt_exclusive": end_dt.isoformat()},
        "requested_cutoff_dt": cutoff_dt.isoformat(),
        "raw_sha256": "a" * 64,
        "normalized_sha256": "b" * 64,
        "repair_normalized_sha256": "c" * 64,
        "observed_at": "2026-08-03T15:05:00",
        "count": 1,
    }
    raw_page = {
        "symbol": "sh.600000",
        "endpoint": "1.2.3.4:7709",
        "attempt": 2,
        "page": 0,
        "range": {"start_dt": start_dt.isoformat(), "end_dt_exclusive": end_dt.isoformat()},
        "raw_sha256": "d" * 64,
        "count": 1,
    }
    assert repair._validate_real_tdx_evidence(
        [raw_page, event],
        symbol="sh.600000",
        start_dt=start_dt,
        end_dt_exclusive=end_dt,
        cutoff_dt=cutoff_dt,
        normalized_digest="c" * 64,
    )
    with pytest.raises(RepairError, match="endpoint is missing or diagnostic"):
        repair._validate_real_tdx_evidence(
            [
                {**raw_page, "endpoint": "diagnostic:custom_fetcher"},
                {**event, "endpoint": "diagnostic:custom_fetcher"},
            ],
            symbol="sh.600000",
            start_dt=start_dt,
            end_dt_exclusive=end_dt,
            cutoff_dt=cutoff_dt,
            normalized_digest="c" * 64,
        )


def test_tdx_evidence_ignores_failed_attempt_before_successful_attempt() -> None:
    start_dt = datetime(2026, 8, 3, 9, 30)
    cutoff_dt = datetime(2026, 8, 3, 15, 0)
    end_dt = datetime(2026, 8, 3, 15, 5)
    expected_range = {"start_dt": start_dt.isoformat(), "end_dt_exclusive": end_dt.isoformat()}
    failed = {
        "symbol": "sh.600000",
        "endpoint": "failed-host:7709",
        "attempt": 1,
        "page": "error",
        "range": expected_range,
        "count": 0,
        "rejected": ["transport"],
    }
    success_page = {
        "symbol": "sh.600000",
        "endpoint": "success-host:7709",
        "attempt": 2,
        "page": 0,
        "range": expected_range,
        "raw_sha256": "a" * 64,
        "count": 1,
    }
    success_normalized = {
        "symbol": "sh.600000",
        "endpoint": "success-host:7709",
        "attempt": 2,
        "page": "normalized",
        "range": expected_range,
        "raw_sha256": "b" * 64,
        "normalized_sha256": "c" * 64,
        "repair_normalized_sha256": "d" * 64,
        "observed_at": "2026-08-03T15:05:00",
        "count": 1,
    }
    selected = repair._validate_real_tdx_evidence(
        [failed, success_page, success_normalized],
        symbol="sh.600000",
        start_dt=start_dt,
        end_dt_exclusive=end_dt,
        cutoff_dt=cutoff_dt,
        normalized_digest="d" * 64,
    )
    assert [item["page"] for item in selected] == [0, "normalized"]
    assert all(item["attempt"] == 2 for item in selected)


def test_tdx_evidence_success_attempt_requires_monotonic_pages_and_final_normalized() -> None:
    start_dt = datetime(2026, 8, 3, 9, 30)
    cutoff_dt = datetime(2026, 8, 3, 15, 0)
    end_dt = datetime(2026, 8, 3, 15, 5)
    expected_range = {"start_dt": start_dt.isoformat(), "end_dt_exclusive": end_dt.isoformat()}

    def event(attempt: int, page: int | str, *, endpoint: str = "ok-host:7709") -> dict[str, object]:
        return {
            "symbol": "sh.600000",
            "endpoint": endpoint,
            "attempt": attempt,
            "page": page,
            "range": expected_range,
            "raw_sha256": "a" * 64,
            "normalized_sha256": "b" * 64,
            "repair_normalized_sha256": "c" * 64,
            "observed_at": "2026-08-03T15:05:00",
            "count": 1,
        }

    valid = [event(1, 0), event(1, "normalized")]
    assert repair._validate_real_tdx_evidence(
        valid,
        symbol="sh.600000",
        start_dt=start_dt,
        end_dt_exclusive=end_dt,
        cutoff_dt=cutoff_dt,
        normalized_digest="c" * 64,
    )
    with pytest.raises(RepairError, match="attempts are not monotonic"):
        repair._validate_real_tdx_evidence(
            [event(2, 0), event(1, 1), event(2, "normalized")],
            symbol="sh.600000",
            start_dt=start_dt,
            end_dt_exclusive=end_dt,
            cutoff_dt=cutoff_dt,
            normalized_digest="c" * 64,
        )
    with pytest.raises(RepairError, match="lacks exactly one normalized"):
        repair._validate_real_tdx_evidence(
            [event(1, 0), event(1, 2), event(1, "normalized")],
            symbol="sh.600000",
            start_dt=start_dt,
            end_dt_exclusive=end_dt,
            cutoff_dt=cutoff_dt,
            normalized_digest="c" * 64,
        )
    with pytest.raises(RepairError, match="contains an error event"):
        repair._validate_real_tdx_evidence(
            [event(1, 0), {**event(1, "normalized"), "page": "error"}, event(1, "normalized")],
            symbol="sh.600000",
            start_dt=start_dt,
            end_dt_exclusive=end_dt,
            cutoff_dt=cutoff_dt,
            normalized_digest="c" * 64,
        )


def test_fixed11_projection_accepts_canary_and_apply_target_shapes_exactly() -> None:
    canary_records = [
        {
            "symbol": f"sh.{600000 + index:06d}",
            "status": "validated",
            "candidate_sha256": f"{index + 1:064x}",
            "staged_sha256": f"{index + 101:064x}",
            "first_dt": f"2026-08-03T09:{30 + index:02d}:00",
            "last_dt": "2026-08-03T15:00:00",
            "row_count": 800 + index,
        }
        for index in range(11)
    ]
    receipt_map = repair._fixed11_candidate_map(canary_records)
    assert len(receipt_map) == 11
    apply_targets = [
        {
            "symbol": record["symbol"],
            "candidate_sha256": record["candidate_sha256"],
            "staged_sha256": record["staged_sha256"],
            "staged_first_dt": record["first_dt"],
            "staged_last_dt": record["last_dt"],
            "staged_row_count": record["row_count"],
        }
        for record in canary_records
    ]
    assert repair._fixed11_candidate_map(apply_targets, symbols=receipt_map.keys()) == receipt_map
    assert repair._canonical_json(repair._fixed11_candidate_map(apply_targets)) == repair._canonical_json(receipt_map)
    apply_targets[-1]["staged_sha256"] = "f" * 64
    assert repair._fixed11_candidate_map(apply_targets, symbols=receipt_map.keys()) != receipt_map


def test_canary_failure_audit_persistence_error_is_not_swallowed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    roots = {
        "cache_root": tmp_path / "cache",
        "staging_root": tmp_path / "staging",
        "quarantine_root": tmp_path / "quarantine",
        "manifest_path": tmp_path / "manifest.json",
        "journal_path": tmp_path / "journal.json",
        "lock_path": tmp_path / "lock",
    }
    targets = [
        {"symbol": f"sh.6000{i:02d}", "classification": "legacy_sentinel", "cache_path": str(tmp_path / f"{i}.json")}
        for i in range(3)
    ] + [
        {"symbol": f"sz.0000{i:02d}", "classification": "clean_prior_topup", "cache_path": str(tmp_path / f"{i + 3}.json")}
        for i in range(8)
    ]
    plan = {
        "strict_source": True,
        "plan_digest": "d" * 64,
        "base_level": "5M",
        "window": {"start_dt": "2026-08-03T09:30:00", "cutoff_dt": "2026-08-03T15:00:00"},
        "calendar_path": str(tmp_path / "calendar.json"),
        "calendar_sha256": "e" * 64,
        "canary_receipt_path": str(tmp_path / "receipt.json"),
        "canary_audit_path": str(tmp_path / "audit.json"),
        "targets": targets,
    }
    monkeypatch.setattr(repair, "_ensure_source_authorization_shas", lambda _plan: None)
    monkeypatch.setattr(repair, "_ensure_target_shas", lambda _plan: None)
    monkeypatch.setattr(repair, "_plan_roots", lambda _plan: roots)
    monkeypatch.setattr(repair, "_file_has_sha", lambda *_args: True)
    monkeypatch.setattr(repair, "TradingCalendar", lambda *_args: object())
    monkeypatch.setattr(repair, "_raw_cache_rows", lambda _path: (_ for _ in ()).throw(RepairError("canary boom")))
    monkeypatch.setattr(repair, "_atomic_json", lambda *_args: (_ for _ in ()).throw(OSError("audit disk full")))
    with pytest.raises(RepairError, match=r"original=.*canary target validation failed.*persistence=OSError: audit disk full"):
        repair._canary_repair_locked(plan)


def test_canonical_stale_artifacts_are_archived_before_new_plan(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ops = tmp_path / "ops"
    state = tmp_path / "state"
    cache_root = tmp_path / "cache"
    staging_root = tmp_path / "staging"
    quarantine_root = tmp_path / "quarantine"
    manifest = ops / "a_share_kline_repair.json"
    journal = state / "a_share_kline_repair.journal.json"
    monkeypatch.setattr(repair, "CLI_CANONICAL_CACHE_ROOT", cache_root)
    monkeypatch.setattr(repair, "CLI_CANONICAL_STAGING_ROOT", staging_root)
    monkeypatch.setattr(repair, "CLI_CANONICAL_QUARANTINE_ROOT", quarantine_root)
    monkeypatch.setattr(repair, "CLI_CANONICAL_STATE_ROOT", state)
    monkeypatch.setattr(repair, "CLI_CANONICAL_MANIFEST", manifest)
    monkeypatch.setattr(repair, "CLI_CANONICAL_JOURNAL", journal)
    monkeypatch.setattr(repair, "CLI_CANONICAL_LOCK", state / "a_share_daily_scan.lock")
    ops.mkdir(parents=True)
    state.mkdir(parents=True)
    plan_path = repair._canonical_plan_path()
    plan_path.write_text(json.dumps({"schema_version": "a_share_kline_cache_repair_plan_v2", "plan_digest": "old"}), encoding="utf-8")
    manifest.write_text(json.dumps({"schema_version": repair.REPAIR_SCHEMA_VERSION, "plan_digest": "old"}), encoding="utf-8")
    plan = {
        "schema_version": repair.REPAIR_PLAN_SCHEMA_VERSION,
        "strict_source": True,
        "repair_policy": repair.REPAIR_POLICY,
        "repair_policy_revision": repair.REPAIR_POLICY_REVISION,
        "candidate_merge_revision": repair.REPAIR_CANDIDATE_MERGE_REVISION,
        "plan_path": str(plan_path),
        "canary_receipt_path": str(repair._canonical_canary_receipt_path()),
        "canary_audit_path": str(repair._canonical_canary_audit_path()),
        "audit_path": str(repair._canonical_apply_audit_path()),
        "cache_root": str(cache_root),
        "staging_root": str(staging_root),
        "quarantine_root": str(quarantine_root),
        "manifest_path": str(manifest),
        "journal_path": str(journal),
        "lock_path": str(state / "a_share_daily_scan.lock"),
        "state_root": str(state),
        "source_run": str(tmp_path / "source"),
        "calendar_path": str(repair.DEFAULT_CALENDAR.resolve()),
        "calendar_sha256": repair._sha256_file(repair.DEFAULT_CALENDAR),
        "targets": [],
    }
    plan["roots"] = {key: plan[key] for key in ("cache_root", "staging_root", "quarantine_root", "manifest_path", "journal_path", "lock_path")}
    plan["plan_digest"] = repair._plan_digest(plan)
    payload = dry_run_repair(plan, manifest_path=manifest)
    archive = payload.get("canonical_archive")
    assert isinstance(archive, dict)
    assert archive["file_count"] == 2
    assert Path(archive["manifest_path"]).is_file()
    assert Path(str(archive["manifest_path"]).replace("archive_manifest.json", "archive_manifest.sha256")).is_file()
    assert plan_path.is_file()
    saved = json.loads(plan_path.read_text(encoding="utf-8"))
    assert saved["schema_version"] == repair.REPAIR_PLAN_SCHEMA_VERSION


def _canonical_dry_run_domain(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[dict[str, object], Path, Path, Path]:
    """Build an isolated canonical domain for transaction-ordering tests."""

    ops = tmp_path / "ops"
    state = tmp_path / "state"
    cache_root = tmp_path / "cache"
    staging_root = tmp_path / "staging"
    quarantine_root = tmp_path / "quarantine"
    manifest = ops / "a_share_kline_repair.json"
    # Keep the isolated fixture below the Windows MAX_PATH boundary while the
    # production constant remains the full canonical journal filename.
    journal = state / "j.json"
    monkeypatch.setattr(repair, "CLI_CANONICAL_CACHE_ROOT", cache_root)
    monkeypatch.setattr(repair, "CLI_CANONICAL_STAGING_ROOT", staging_root)
    monkeypatch.setattr(repair, "CLI_CANONICAL_QUARANTINE_ROOT", quarantine_root)
    monkeypatch.setattr(repair, "CLI_CANONICAL_STATE_ROOT", state)
    monkeypatch.setattr(repair, "CLI_CANONICAL_MANIFEST", manifest)
    monkeypatch.setattr(repair, "CLI_CANONICAL_JOURNAL", journal)
    monkeypatch.setattr(repair, "CLI_CANONICAL_LOCK", state / "a_share_daily_scan.lock")
    ops.mkdir(parents=True)
    state.mkdir(parents=True)
    plan_path = repair._canonical_plan_path()
    plan_path.write_bytes(b"old-plan")
    manifest.write_bytes(b"old-manifest")
    plan: dict[str, object] = {
        "schema_version": repair.REPAIR_PLAN_SCHEMA_VERSION,
        "strict_source": True,
        "repair_policy": repair.REPAIR_POLICY,
        "repair_policy_revision": repair.REPAIR_POLICY_REVISION,
        "candidate_merge_revision": repair.REPAIR_CANDIDATE_MERGE_REVISION,
        "plan_path": str(plan_path),
        "canary_receipt_path": str(repair._canonical_canary_receipt_path()),
        "canary_audit_path": str(repair._canonical_canary_audit_path()),
        "audit_path": str(repair._canonical_apply_audit_path()),
        "cache_root": str(cache_root),
        "staging_root": str(staging_root),
        "quarantine_root": str(quarantine_root),
        "manifest_path": str(manifest),
        "journal_path": str(journal),
        "lock_path": str(state / "a_share_daily_scan.lock"),
        "state_root": str(state),
        "source_run": str(tmp_path / "source"),
        "calendar_path": str(repair.DEFAULT_CALENDAR.resolve()),
        "calendar_sha256": repair._sha256_file(repair.DEFAULT_CALENDAR),
        "targets": [],
    }
    plan["roots"] = {key: plan[key] for key in ("cache_root", "staging_root", "quarantine_root", "manifest_path", "journal_path", "lock_path")}
    plan["plan_digest"] = repair._plan_digest(plan)
    return plan, plan_path, manifest, journal


def _strict_apply_order_plan(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[dict[str, object], Path, Path, Path, dict[str, object]]:
    plan, plan_path, manifest, journal = _canonical_dry_run_domain(tmp_path, monkeypatch)
    active = Path(plan["cache_root"]) / "5M" / "sh_600000.json"
    target: dict[str, object] = {
        "symbol": "sh.600000",
        "cache_path": str(active),
        "original_sha256": "a" * 64,
        "post_sha256": "b" * 64,
    }
    plan.update({
        "base_level": "5M",
        "min_rows": 800,
        "calendar_path": str(repair.DEFAULT_CALENDAR.resolve()),
        "calendar_sha256": repair._sha256_file(repair.DEFAULT_CALENDAR),
        "window": {
            "start_dt": "2026-08-03T09:30:00",
            "cutoff_dt": "2026-08-03T15:00:00",
            "end_dt_exclusive": "2026-08-03T15:05:00",
        },
        "targets": [target],
    })
    plan["plan_digest"] = repair._plan_digest(plan)
    return plan, plan_path, manifest, journal, target


def test_strict_apply_applied_reentry_recovers_journal_inside_lock_without_live_check(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    plan, _plan_path, manifest, journal, target = _strict_apply_order_plan(tmp_path, monkeypatch)
    prior = {
        "schema_version": repair.REPAIR_SCHEMA_VERSION,
        "status": "APPLIED",
        "plan_digest": plan["plan_digest"],
        "roots": dict(plan["roots"]),
        "targets": [dict(target)],
        "source_authorization": {},
        "removed_legacy_13_00": {},
    }
    manifest.write_text(json.dumps(prior), encoding="utf-8")
    journal.write_text(json.dumps({"status": "COMMITTED", "phase": "COMMITTED"}), encoding="utf-8")
    events: list[str] = []

    class RecordingLock:
        def __init__(self, _path: Path) -> None:
            events.append("lock_construct")

        def __enter__(self) -> "RecordingLock":
            events.append("lock_enter")
            return self

        def __exit__(self, *_args: object) -> None:
            events.append("lock_exit")

    def validate(_plan: object, *, check_live_targets: bool = True) -> dict[str, Path]:
        events.append(f"validate:{check_live_targets}")
        return {key: Path(value) for key, value in plan["roots"].items()}

    def validate_recovery(_plan: object, **_kwargs: object) -> dict[str, Path]:
        events.append("validate_recovery")
        return {key: Path(value) for key, value in plan["roots"].items()}

    def recover(path: Path, *, lock_path: Path, lock_held: bool = False) -> dict[str, object]:
        assert lock_held is True
        events.append("recover")
        path.write_text(json.dumps({"status": "COMMITTED", "phase": "COMMITTED"}), encoding="utf-8")
        return {"status": "COMMITTED"}

    monkeypatch.setattr(repair, "RunLock", RecordingLock)
    monkeypatch.setattr(repair, "_validate_recovery_canonical_roots", validate_recovery)
    monkeypatch.setattr(repair, "_validate_strict_apply_plan", validate)
    monkeypatch.setattr(repair, "recover_repair_journal", recover)
    monkeypatch.setattr(repair, "_strict_validate_manifest_payload", lambda *_args, **_kwargs: {})
    monkeypatch.setattr(repair, "_file_has_sha", lambda *_args, **_kwargs: True)
    monkeypatch.setattr(repair, "_validate_canary_receipt", lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("receipt must not be checked on APPLIED re-entry")))
    result = apply_repair(
        plan,
        manifest_path=manifest,
        staging_root=Path(plan["staging_root"]),
        quarantine_root=Path(plan["quarantine_root"]),
        lock_path=Path(plan["lock_path"]),
        start_dt=datetime(2026, 8, 3, 9, 30),
        end_dt_exclusive=datetime(2026, 8, 3, 15, 5),
        min_rows=800,
    )
    assert result == prior
    assert events.index("lock_enter") < events.index("validate_recovery") < events.index("recover")
    assert "validate:True" not in events


def test_strict_apply_recovers_partial_replacement_before_live_check_and_receipt(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    plan, _plan_path, manifest, journal, _target = _strict_apply_order_plan(tmp_path, monkeypatch)
    manifest.unlink()
    journal.write_text(json.dumps({"status": "QUARANTINED", "phase": "REPLACED"}), encoding="utf-8")
    events: list[str] = []

    class RecordingLock:
        def __init__(self, _path: Path) -> None:
            events.append("lock_construct")

        def __enter__(self) -> "RecordingLock":
            events.append("lock_enter")
            return self

        def __exit__(self, *_args: object) -> None:
            events.append("lock_exit")

    def validate(_plan: object, *, check_live_targets: bool = True) -> dict[str, Path]:
        events.append(f"validate:{check_live_targets}")
        return {key: Path(value) for key, value in plan["roots"].items()}

    def validate_recovery(_plan: object, **_kwargs: object) -> dict[str, Path]:
        events.append("validate_recovery")
        return {key: Path(value) for key, value in plan["roots"].items()}

    def recover(path: Path, *, lock_path: Path, lock_held: bool = False) -> dict[str, object]:
        assert lock_held is True
        events.append("recover")
        path.unlink()
        return {"status": "ROLLED_BACK"}

    def receipt(*_args: object, **_kwargs: object) -> Mapping[str, object]:
        events.append("receipt")
        raise RepairError("receipt gate reached after recovery")

    monkeypatch.setattr(repair, "RunLock", RecordingLock)
    monkeypatch.setattr(repair, "_validate_recovery_canonical_roots", validate_recovery)
    monkeypatch.setattr(repair, "_validate_strict_apply_plan", validate)
    monkeypatch.setattr(repair, "recover_repair_journal", recover)
    monkeypatch.setattr(repair, "_validate_canary_receipt", receipt)
    with pytest.raises(RepairError, match="receipt gate reached after recovery"):
        apply_repair(
            plan,
            manifest_path=manifest,
            staging_root=Path(plan["staging_root"]),
            quarantine_root=Path(plan["quarantine_root"]),
            lock_path=Path(plan["lock_path"]),
            start_dt=datetime(2026, 8, 3, 9, 30),
            end_dt_exclusive=datetime(2026, 8, 3, 15, 5),
            min_rows=800,
        )
    assert events.index("lock_enter") < events.index("validate_recovery") < events.index("recover") < events.index("validate:True") < events.index("receipt")


def test_cli_apply_structural_gate_does_not_check_live_targets_before_apply(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    plan, plan_path, _manifest, _journal, _target = _strict_apply_order_plan(tmp_path, monkeypatch)
    plan_path.write_text(json.dumps(plan), encoding="utf-8")
    calls: list[str] = []

    def validate(_plan: object, *, check_live_targets: bool = True) -> dict[str, Path]:
        calls.append(f"validate:{check_live_targets}")
        return {key: Path(value) for key, value in plan["roots"].items()}

    def validate_recovery(_plan: object, **_kwargs: object) -> dict[str, Path]:
        calls.append("validate_recovery")
        return {key: Path(value) for key, value in plan["roots"].items()}

    monkeypatch.setattr(repair, "_validate_recovery_canonical_roots", validate_recovery)
    monkeypatch.setattr(repair, "_validate_strict_apply_plan", validate)
    monkeypatch.setattr(repair, "_enforce_production_cli_roots", lambda _plan: None)
    monkeypatch.setattr(
        repair,
        "apply_repair",
        lambda *_args, **_kwargs: {"status": "APPLIED"},
    )
    assert repair.main(["--plan", str(plan_path), "--apply"]) == 0
    assert calls == []


def test_cli_apply_rejects_non_applied_terminal_without_ok(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    plan, plan_path, _manifest, _journal, _target = _strict_apply_order_plan(tmp_path, monkeypatch)
    plan_path.write_text(json.dumps(plan), encoding="utf-8")
    monkeypatch.setattr(repair, "_validate_recovery_canonical_roots", lambda _plan, **_kwargs: {key: Path(value) for key, value in plan["roots"].items()})
    monkeypatch.setattr(repair, "apply_repair", lambda *_args, **_kwargs: {"status": "DRY_RUN"})
    with pytest.raises(RepairError, match="did not reach APPLIED"):
        repair.main(["--plan", str(plan_path), "--apply"])


def test_canonical_dry_run_recovers_manifest_pending_journal_before_archive(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    plan, plan_path, manifest, journal_path = _canonical_dry_run_domain(tmp_path, monkeypatch)
    journal_path.write_text(
        json.dumps({
            "schema_version": repair.REPAIR_JOURNAL_SCHEMA_VERSION,
            "status": "MANIFEST_PENDING",
            "phase": "MANIFEST_PENDING",
            "plan_digest": plan["plan_digest"],
            "plan": plan,
        }),
        encoding="utf-8",
    )
    calls: list[tuple[Path, Path, bool]] = []

    def recover(path: Path, *, lock_path: Path, lock_held: bool = False) -> dict[str, object]:
        calls.append((path, lock_path, lock_held))
        recovered = {
            "schema_version": repair.REPAIR_JOURNAL_SCHEMA_VERSION,
            "status": "ROLLED_BACK",
            "phase": "ROLLED_BACK",
            "plan_digest": "o" * 64,
        }
        path.write_text(json.dumps(recovered), encoding="utf-8")
        return recovered

    monkeypatch.setattr(repair, "recover_repair_journal", recover)
    payload = dry_run_repair(plan, manifest_path=manifest)
    assert calls == [(journal_path.resolve(), Path(plan["lock_path"]).resolve(), True)]
    assert payload["canonical_archive"]["file_count"] == 3
    assert plan_path.is_file() and manifest.is_file()


def test_canonical_dry_run_recovery_failure_keeps_stale_artifacts_untouched(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    plan, plan_path, manifest, journal_path = _canonical_dry_run_domain(tmp_path, monkeypatch)
    journal_before = json.dumps({
        "schema_version": repair.REPAIR_JOURNAL_SCHEMA_VERSION,
        "status": "QUARANTINED",
        "phase": "QUARANTINED",
        "plan_digest": plan["plan_digest"],
        "plan": plan,
    }).encode("utf-8")
    journal_path.write_bytes(journal_before)
    plan_before = plan_path.read_bytes()
    manifest_before = manifest.read_bytes()
    monkeypatch.setattr(
        repair,
        "recover_repair_journal",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(RepairError("recovery refused")),
    )
    with pytest.raises(RepairError, match="recovery refused"):
        dry_run_repair(plan, manifest_path=manifest)
    assert plan_path.read_bytes() == plan_before
    assert manifest.read_bytes() == manifest_before
    assert journal_path.read_bytes() == journal_before
    assert not (manifest.parent / "archive").exists()


def test_canonical_dry_run_same_plan_applied_committed_reentry_preserves_manifest(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    plan, plan_path, manifest, journal_path = _canonical_dry_run_domain(tmp_path, monkeypatch)
    plan_path.write_text(json.dumps(plan), encoding="utf-8")
    prior = repair._manifest_defaults(plan, mode="apply", manifest_path=manifest)
    prior.update({"status": "APPLIED", "marker": "keep-terminal-bytes"})
    manifest.write_text(json.dumps(prior, separators=(",", ":")), encoding="utf-8")
    journal_path.write_text(
        json.dumps({
            "schema_version": repair.REPAIR_JOURNAL_SCHEMA_VERSION,
            "status": "COMMITTED",
            "phase": "COMMITTED",
            "plan_digest": "old-journal",
        }),
        encoding="utf-8",
    )
    before_manifest = manifest.read_bytes()
    before_plan = plan_path.read_bytes()
    result = dry_run_repair(plan, manifest_path=manifest)
    assert result == prior
    assert manifest.read_bytes() == before_manifest
    assert plan_path.read_bytes() == before_plan


@pytest.mark.parametrize("terminal_status", ["DRY_RUN", "APPLIED", "ROLLED_BACK"])
def test_canonical_dry_run_terminal_statuses_are_validated_and_preserved(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    terminal_status: str,
) -> None:
    plan, plan_path, manifest, journal_path = _canonical_dry_run_domain(tmp_path, monkeypatch)
    plan_path.write_text(json.dumps(plan), encoding="utf-8")
    prior = repair._manifest_defaults(plan, mode="apply", manifest_path=manifest)
    prior["status"] = terminal_status
    manifest.write_text(json.dumps(prior, separators=(",", ":")), encoding="utf-8")
    journal_path.write_text(json.dumps({"status": "COMMITTED", "phase": "COMMITTED"}), encoding="utf-8")
    before = manifest.read_bytes()
    result = dry_run_repair(plan, manifest_path=manifest)
    assert result == prior
    assert manifest.read_bytes() == before


@pytest.mark.parametrize("bad_status", ["FAILED", "UNKNOWN", "SUCCEEDED"])
def test_canonical_dry_run_rejects_unlisted_same_plan_status_without_mutation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    bad_status: str,
) -> None:
    plan, plan_path, manifest, journal_path = _canonical_dry_run_domain(tmp_path, monkeypatch)
    plan_path.write_text(json.dumps(plan), encoding="utf-8")
    prior = repair._manifest_defaults(plan, mode="apply", manifest_path=manifest)
    prior["status"] = bad_status
    manifest.write_text(json.dumps(prior, separators=(",", ":")), encoding="utf-8")
    journal_path.write_text(json.dumps({"status": "IN_PROGRESS", "phase": "IN_PROGRESS"}), encoding="utf-8")
    before_manifest = manifest.read_bytes()
    before_plan = plan_path.read_bytes()
    before_journal = journal_path.read_bytes()
    with pytest.raises(RepairError, match="unsupported terminal status"):
        dry_run_repair(plan, manifest_path=manifest)
    assert manifest.read_bytes() == before_manifest
    assert plan_path.read_bytes() == before_plan
    assert journal_path.read_bytes() == before_journal


def test_canonical_dry_run_validates_roots_before_archive_side_effects(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    plan, plan_path, manifest, _journal_path = _canonical_dry_run_domain(tmp_path, monkeypatch)
    plan["cache_root"] = str(tmp_path / "outside-cache")
    plan["plan_digest"] = repair._plan_digest(plan)
    plan_before = plan_path.read_bytes()
    manifest_before = manifest.read_bytes()
    with pytest.raises(RepairError, match="root is not canonical"):
        dry_run_repair(plan, manifest_path=manifest)
    assert plan_path.read_bytes() == plan_before
    assert manifest.read_bytes() == manifest_before
    assert not (manifest.parent / "archive").exists()


def test_reparse_component_is_rejected_when_platform_supports_symlinks(tmp_path: Path) -> None:
    target = tmp_path / "target"
    target.mkdir()
    link = tmp_path / "link"
    try:
        link.symlink_to(target, target_is_directory=True)
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"directory symlinks unavailable: {exc}")
    with pytest.raises(RepairError, match="symlink/junction/reparse"):
        repair._validate_no_reparse_components(link / "child", label="test path")
    with pytest.raises(RepairError, match="escapes lexical parent"):
        repair._validate_lexical_containment(tmp_path / "outside", tmp_path / "parent", label="test containment")


def test_transaction_file_ops_fail_closed_on_identity_or_sha_drift(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    source = tmp_path / "source.json"
    destination = tmp_path / "destination.json"
    source.write_bytes(b"source")

    real_identity = repair._file_identity
    real_sha = repair._sha256_file
    identity_calls = {"count": 0}

    def drift_identity(path: Path) -> tuple[int, int, int, int]:
        identity_calls["count"] += 1
        value = real_identity(path)
        if identity_calls["count"] == 2:
            return (*value[:3], value[3] + 1)
        return value

    # Keep the test focused on the move's second identity check rather than
    # consuming calls from _read_bytes_verified's own read verification.
    monkeypatch.setattr(repair, "_file_identity", drift_identity)
    monkeypatch.setattr(
        repair,
        "_sha256_file",
        lambda path: hashlib.sha256(Path(path).read_bytes()).hexdigest(),
    )
    with pytest.raises(RepairError, match="source changed before move"):
        repair._safe_replace(source, destination, destination_root=tmp_path, label="test move")
    assert source.read_bytes() == b"source"
    assert not destination.exists()

    with pytest.raises(RepairError, match="target SHA drift"):
        repair._safe_unlink(source, expected_sha="0" * 64, label="test unlink")
    assert source.read_bytes() == b"source"


def _canonical_record_fixture(monkeypatch: pytest.MonkeyPatch) -> tuple[dict[str, object], dict[str, Path], dict[str, object]]:
    monkeypatch.setattr(repair, "EXPECTED_INVALID_KLINE_COUNT", 1)
    roots = {
        "cache_root": repair.CLI_CANONICAL_CACHE_ROOT.resolve(),
        "staging_root": repair.CLI_CANONICAL_STAGING_ROOT.resolve(),
        "quarantine_root": repair.CLI_CANONICAL_QUARANTINE_ROOT.resolve(),
        "manifest_path": repair.CLI_CANONICAL_MANIFEST.resolve(),
        "journal_path": repair.CLI_CANONICAL_JOURNAL.resolve(),
        "lock_path": repair.CLI_CANONICAL_LOCK.resolve(),
    }
    symbol = "sh.600000"
    active = repair.cache_path_for_symbol(roots["cache_root"], symbol, "5M").resolve()
    before = "a" * 64
    plan: dict[str, object] = {
        "schema_version": repair.REPAIR_PLAN_SCHEMA_VERSION,
        "repair_policy": repair.REPAIR_POLICY,
        "repair_policy_revision": repair.REPAIR_POLICY_REVISION,
        "candidate_merge_revision": repair.REPAIR_CANDIDATE_MERGE_REVISION,
        "strict_source": True,
        "base_level": "5M",
        "plan_path": str(repair.CLI_CANONICAL_PLAN),
        "canary_receipt_path": str(repair.CLI_CANONICAL_CANARY_RECEIPT),
        "canary_audit_path": str(repair.CLI_CANONICAL_CANARY_AUDIT),
        "audit_path": str(repair.CLI_CANONICAL_APPLY_AUDIT),
        "roots": {key: str(value) for key, value in roots.items()},
        **{key: str(value) for key, value in roots.items()},
        "state_root": str(repair.CLI_CANONICAL_STATE_ROOT),
        "targets": [{"symbol": symbol, "cache_path": str(active), "original_sha256": before}],
    }
    plan["plan_digest"] = repair._plan_digest(plan)
    quarantine = (roots["quarantine_root"] / "5M" / f"{active.name}.{before}.bak").resolve()
    staged = (roots["staging_root"] / "5M" / active.name).resolve()
    payload = {
        "plan_digest": plan["plan_digest"],
        "manifest": str(roots["manifest_path"]),
        "plan_path": str(repair.CLI_CANONICAL_PLAN),
        "canary_receipt_path": str(repair.CLI_CANONICAL_CANARY_RECEIPT),
        "canary_audit_path": str(repair.CLI_CANONICAL_CANARY_AUDIT),
        "audit_path": str(repair.CLI_CANONICAL_APPLY_AUDIT),
        "repair_policy": repair.REPAIR_POLICY,
        "repair_policy_revision": repair.REPAIR_POLICY_REVISION,
        "candidate_merge_revision": repair.REPAIR_CANDIDATE_MERGE_REVISION,
        "audit_sha256": "c" * 64,
        "candidate_merge_digest": "d" * 64,
        "canary_audit_sha256": "e" * 64,
        "canary_candidate_merge_digest": "f" * 64,
        "historical_values_adopted": 0,
        "plan": dict(plan),
        "roots": {key: str(value) for key, value in roots.items()},
        "targets": [{
            "symbol": symbol,
            "cache_path": str(active),
            "original_sha256": before,
            "quarantine_path": str(quarantine),
            "staged_path": str(staged),
            "post_sha256": "b" * 64,
        }],
    }
    return plan, roots, payload


def test_strict_fake_journal_target_cannot_escape_canonical_cache(monkeypatch: pytest.MonkeyPatch) -> None:
    plan, roots, payload = _canonical_record_fixture(monkeypatch)
    symbol = "sh.600000"
    record = {
        "symbol": symbol,
        "cache_path": str(Path("C:/external/evil.json")),
        "before_sha256": "a" * 64,
        "quarantine_path": payload["targets"][0]["quarantine_path"],
        "staged_path": payload["targets"][0]["staged_path"],
        "replacement_sha256": "b" * 64,
        "rollback_tmp_path": "",
    }
    journal = {
        "schema_version": repair.REPAIR_JOURNAL_SCHEMA_VERSION,
        "operation": "apply",
        "repair_policy": repair.REPAIR_POLICY,
        "repair_policy_revision": repair.REPAIR_POLICY_REVISION,
        "candidate_merge_revision": repair.REPAIR_CANDIDATE_MERGE_REVISION,
        "audit_path": payload["audit_path"],
        "canary_audit_path": payload["canary_audit_path"],
        "audit_sha256": payload["audit_sha256"],
        "candidate_merge_digest": payload["candidate_merge_digest"],
        "canary_audit_sha256": payload["canary_audit_sha256"],
        "canary_candidate_merge_digest": payload["canary_candidate_merge_digest"],
        "historical_values_adopted": 0,
        "manifest_path": str(roots["manifest_path"]),
        "plan": plan,
        "manifest_payload": payload,
        "manifest_payload_digest": repair._sha256_bytes(repair._canonical_json(payload).encode("utf-8")),
        "targets": [record],
    }
    digest = repair._journal_targets_digest([record])
    journal["target_records_digest"] = digest
    journal["targets_digest"] = digest
    with pytest.raises(RepairError, match="active path drift"):
        repair._strict_validate_journal_records(journal, plan=plan, roots=roots)


def test_strict_rollback_manifest_target_cannot_escape_canonical_cache(monkeypatch: pytest.MonkeyPatch) -> None:
    plan, roots, payload = _canonical_record_fixture(monkeypatch)
    payload["targets"][0]["cache_path"] = str(Path("C:/external/evil.json"))
    with pytest.raises(RepairError, match="active path drift"):
        repair._strict_validate_manifest_payload(payload, plan, roots, require_post_sha=True)


def test_strict_apply_requires_exact_plan_end_exclusive(monkeypatch: pytest.MonkeyPatch) -> None:
    plan, roots, _payload = _canonical_record_fixture(monkeypatch)
    plan.update({
        "window": {
            "start_dt": "2026-08-03T00:00:00",
            "cutoff_dt": "2026-08-03T15:00:00",
            "end_dt_exclusive": "2026-08-03T15:05:00",
        },
        "min_rows": 800,
    })
    plan["plan_digest"] = repair._plan_digest(plan)
    monkeypatch.setattr(repair, "_validate_strict_apply_plan", lambda *args, **kwargs: roots)
    monkeypatch.setattr(repair, "_validate_canary_receipt", lambda *args, **kwargs: {})
    with pytest.raises(RepairError, match="arguments differ"):
        repair.apply_repair(
            plan,
            manifest_path=roots["manifest_path"],
            staging_root=roots["staging_root"],
            quarantine_root=roots["quarantine_root"],
            lock_path=roots["lock_path"],
            start_dt=datetime(2026, 8, 3),
            end_dt_exclusive=datetime(2026, 8, 3, 15, 0),
            min_rows=800,
        )


def test_strict_all_replaced_recovery_rewrites_damaged_manifest(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """A forged/stale APPLIED manifest cannot survive strict recovery."""

    monkeypatch.setattr(repair, "EXPECTED_INVALID_KLINE_COUNT", 1)
    domain = tmp_path / "canonical"
    manifest = domain / "ops" / "a_share_kline_repair.json"
    roots = {
        "cache_root": (domain / "cache").resolve(),
        "staging_root": (domain / "staging").resolve(),
        "quarantine_root": (domain / "quarantine").resolve(),
        "manifest_path": manifest.resolve(),
        "journal_path": (domain / "state" / "a_share_kline_repair.journal.json").resolve(),
        "lock_path": (domain / "state" / "lock").resolve(),
    }
    monkeypatch.setattr(repair, "CLI_CANONICAL_CACHE_ROOT", roots["cache_root"])
    monkeypatch.setattr(repair, "CLI_CANONICAL_STATE_ROOT", (domain / "state").resolve())
    monkeypatch.setattr(repair, "CLI_CANONICAL_STAGING_ROOT", roots["staging_root"])
    monkeypatch.setattr(repair, "CLI_CANONICAL_QUARANTINE_ROOT", roots["quarantine_root"])
    monkeypatch.setattr(repair, "CLI_CANONICAL_MANIFEST", roots["manifest_path"])
    monkeypatch.setattr(repair, "CLI_CANONICAL_JOURNAL", roots["journal_path"])
    monkeypatch.setattr(repair, "CLI_CANONICAL_LOCK", roots["lock_path"])
    monkeypatch.setattr(repair, "CLI_CANONICAL_PLAN", manifest.with_name("a_share_kline_repair.plan.json"))
    monkeypatch.setattr(repair, "CLI_CANONICAL_CANARY_RECEIPT", manifest.with_name("a_share_kline_repair.canary.receipt.json"))
    monkeypatch.setattr(repair, "CLI_CANONICAL_CANARY_AUDIT", manifest.with_name("a_share_kline_repair.canary.audit.json"))
    monkeypatch.setattr(repair, "CLI_CANONICAL_APPLY_AUDIT", (domain / "state" / "a_share_kline_repair.apply.audit.json").resolve())

    symbol = "sh.600000"
    active = repair.cache_path_for_symbol(roots["cache_root"], symbol, "5M").resolve()
    before_bytes = b"trusted-before"
    replacement_bytes = b"trusted-replacement"
    before_sha = hashlib.sha256(before_bytes).hexdigest()
    replacement_sha = hashlib.sha256(replacement_bytes).hexdigest()
    active.parent.mkdir(parents=True, exist_ok=True)
    active.write_bytes(replacement_bytes)
    quarantine = (roots["quarantine_root"] / "5M" / f"{active.name}.{before_sha}.bak").resolve()
    quarantine.parent.mkdir(parents=True, exist_ok=True)
    quarantine.write_bytes(before_bytes)
    staged = (roots["staging_root"] / "5M" / active.name).resolve()
    calendar_path = repair.DEFAULT_CALENDAR.resolve()
    plan: dict[str, object] = {
        "schema_version": repair.REPAIR_PLAN_SCHEMA_VERSION,
        "repair_policy": repair.REPAIR_POLICY,
        "repair_policy_revision": repair.REPAIR_POLICY_REVISION,
        "candidate_merge_revision": repair.REPAIR_CANDIDATE_MERGE_REVISION,
        "strict_source": True,
        "base_level": "5M",
        "source_run": str((domain / "source").resolve()),
        "calendar_path": str(calendar_path),
        "calendar_sha256": hashlib.sha256(calendar_path.read_bytes()).hexdigest(),
        "plan_path": str(repair._canonical_plan_path()),
        "canary_receipt_path": str(repair._canonical_canary_receipt_path()),
        "canary_audit_path": str(repair._canonical_canary_audit_path()),
        "audit_path": str(repair._canonical_apply_audit_path()),
        "roots": {key: str(value) for key, value in roots.items()},
        **{key: str(value) for key, value in roots.items()},
        "state_root": str(repair.CLI_CANONICAL_STATE_ROOT.resolve()),
        "targets": [{"symbol": symbol, "cache_path": str(active), "original_sha256": before_sha}],
    }
    plan["plan_digest"] = repair._plan_digest(plan)
    manifest_payload = repair._manifest_defaults(plan, mode="apply", manifest_path=roots["manifest_path"])
    manifest_payload.update({
        "status": "APPLYING",
        "roots": {key: str(value) for key, value in roots.items()},
        "audit_sha256": "a" * 64,
        "candidate_merge_digest": "b" * 64,
        "canary_audit_sha256": "c" * 64,
        "canary_candidate_merge_digest": "d" * 64,
        "historical_values_adopted": 0,
        "targets": [{
            "symbol": symbol,
            "cache_path": str(active),
            "original_sha256": before_sha,
            "quarantine_path": str(quarantine),
            "staged_path": str(staged),
            "post_sha256": replacement_sha,
        }],
    })
    record = {
        "symbol": symbol,
        "cache_path": str(active),
        "before_sha256": before_sha,
        "quarantine_path": str(quarantine),
        "staged_path": str(staged),
        "replacement_sha256": replacement_sha,
        "rollback_tmp_path": "",
        "phase": "REPLACED",
    }
    journal: dict[str, object] = {
        "schema_version": repair.REPAIR_JOURNAL_SCHEMA_VERSION,
        "operation": "apply",
        "repair_policy": repair.REPAIR_POLICY,
        "repair_policy_revision": repair.REPAIR_POLICY_REVISION,
        "candidate_merge_revision": repair.REPAIR_CANDIDATE_MERGE_REVISION,
        "audit_path": manifest_payload["audit_path"],
        "canary_audit_path": manifest_payload["canary_audit_path"],
        "audit_sha256": manifest_payload["audit_sha256"],
        "candidate_merge_digest": manifest_payload["candidate_merge_digest"],
        "canary_audit_sha256": manifest_payload["canary_audit_sha256"],
        "canary_candidate_merge_digest": manifest_payload["canary_candidate_merge_digest"],
        "historical_values_adopted": 0,
        "status": "IN_PROGRESS",
        "phase": "MANIFEST_PENDING",
        "manifest_path": str(roots["manifest_path"]),
        "plan_digest": plan["plan_digest"],
        "plan": plan,
        "manifest_payload": manifest_payload,
        "manifest_payload_digest": repair._sha256_bytes(repair._canonical_json(manifest_payload).encode("utf-8")),
        "roots": {key: str(value) for key, value in roots.items()},
        "targets": [record],
    }
    target_digest = repair._journal_targets_digest([record])
    journal["target_records_digest"] = target_digest
    journal["targets_digest"] = target_digest
    damaged = dict(manifest_payload)
    damaged["status"] = "APPLIED"
    damaged["targets"] = [{**dict(manifest_payload["targets"][0]), "post_sha256": "c" * 64}]
    repair._atomic_json(roots["manifest_path"], damaged)
    roots["journal_path"].parent.mkdir(parents=True, exist_ok=True)
    roots["journal_path"].write_text(json.dumps(journal), encoding="utf-8")
    monkeypatch.setattr(
        repair,
        "_reauthorize_source_for_plan",
        lambda _plan: (_ for _ in ()).throw(AssertionError("source authorization must not gate recovery")),
    )
    monkeypatch.setattr(
        repair,
        "TradingCalendar",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("calendar must not gate recovery")),
    )

    result = repair.recover_repair_journal(
        roots["journal_path"],
        lock_path=roots["lock_path"],
        lock_held=True,
    )
    assert result is not None
    assert result["status"] == "COMMITTED"
    recovered = json.loads(roots["manifest_path"].read_text(encoding="utf-8"))
    assert recovered["status"] == "APPLIED"
    assert recovered["targets"][0]["post_sha256"] == replacement_sha
    assert recovered["targets"][0]["staged_path"] == str(staged)


def test_atomic_json_retries_transient_replace_permission_error(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    target = tmp_path / "state.json"
    calls: list[tuple[Path, Path]] = []

    def flaky_replace(source: str | Path, destination: str | Path, **_: object) -> None:
        calls.append((Path(source), Path(destination)))
        if len(calls) <= 2:
            error = PermissionError(5, "sharing violation")
            error.winerror = 5
            raise error
        os.replace(source, destination)

    monkeypatch.setattr(repair, "_safe_replace", flaky_replace)
    repair._atomic_json(target, {"value": 1})

    assert len(calls) == 3
    assert json.loads(target.read_text(encoding="utf-8")) == {"value": 1}
    assert not list(tmp_path.glob(".state.json.*.tmp"))


def test_new_journal_freezes_manifest_payload_before_digest(tmp_path: Path) -> None:
    roots = {
        "cache_root": tmp_path / "cache",
        "staging_root": tmp_path / "staging",
        "quarantine_root": tmp_path / "quarantine",
        "manifest_path": tmp_path / "state" / "manifest.json",
        "journal_path": tmp_path / "state" / "journal.json",
        "lock_path": tmp_path / "state" / "lock",
    }
    target = {
        "symbol": "sh.600000",
        "cache_path": str(roots["cache_root"] / "5M" / "sh_600000.json"),
        "original_sha256": "a" * 64,
        "post_sha256": "b" * 64,
        "staged_path": str(roots["staging_root"] / "5M" / "sh_600000.json"),
    }
    plan = {"base_level": "5M", "strict_source": False, "targets": [target]}
    payload = {
        "status": "APPLYING",
        "targets": [{"symbol": "sh.600000", "nested": {"value": 1}}],
        "nested": {"items": [1]},
    }
    expected_frozen = json.loads(repair._canonical_json(payload))
    journal = repair._new_journal(
        plan,
        operation="apply",
        manifest_path=roots["manifest_path"],
        roots=roots,
        targets=[target],
        manifest_payload=payload,
    )

    payload["targets"][0]["nested"]["value"] = 999
    payload["nested"]["items"].append(2)

    assert journal["manifest_payload"] == expected_frozen
    assert journal["manifest_payload_digest"] == repair._sha256_bytes(
        repair._canonical_json(expected_frozen).encode("utf-8")
    )


def test_recovery_normalizes_only_exact_legacy_active_post_drift(tmp_path: Path) -> None:
    mutation_symbol = "sh.600000"
    clean_symbol = "sz.000001"
    replacement_sha = "b" * 64
    plan = {
        "schema_version": repair.REPAIR_PLAN_SCHEMA_VERSION,
        "candidate_merge_revision": repair.REPAIR_CANDIDATE_MERGE_REVISION,
        "offline_repair": True,
        "strict_source": True,
        "targets": [
            {"symbol": mutation_symbol, "classification": "legacy_sentinel"},
            {"symbol": clean_symbol, "classification": "clean_prior_topup"},
        ],
        "apply_targets": [mutation_symbol],
        "deferred_clean_targets": [clean_symbol],
    }
    normalized_payload = {
        "status": "APPLYING",
        "targets": [
            {"symbol": mutation_symbol, "active_post_sha256": ""},
            {"symbol": clean_symbol, "active_post_sha256": "c" * 64},
        ],
        "unrelated": {"version": 1},
    }
    drifted_payload = json.loads(repair._canonical_json(normalized_payload))
    drifted_payload["targets"][0]["active_post_sha256"] = replacement_sha
    declared_digest = repair._sha256_bytes(repair._canonical_json(normalized_payload).encode("utf-8"))
    journal = {
        "operation": "apply",
        "manifest_path": str(tmp_path / "journal.json"),
        "manifest_payload": drifted_payload,
        "manifest_payload_digest": declared_digest,
        "targets": [{
            "symbol": mutation_symbol,
            "replacement_sha256": replacement_sha,
            "phase": "REPLACED",
        }],
    }

    recovered = repair._normalize_exact_legacy_apply_manifest_payload(journal, plan)
    assert recovered["manifest_payload"] == normalized_payload
    assert journal["manifest_payload"]["targets"][0]["active_post_sha256"] == replacement_sha

    unrelated_drift = json.loads(repair._canonical_json(drifted_payload))
    unrelated_drift["unrelated"]["version"] = 2
    with pytest.raises(RepairError, match="digest mismatch"):
        repair._normalize_exact_legacy_apply_manifest_payload(
            {**journal, "manifest_payload": unrelated_drift},
            plan,
        )
