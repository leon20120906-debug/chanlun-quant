from __future__ import annotations

import json
import hashlib
import os
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from _paths import add_project_paths
add_project_paths()

from a_share import run_daily_supervised as supervisor  # noqa: E402
from a_share.run_daily_supervised import _parse_args, run_supervised  # noqa: E402
from a_share.run_daily_recommendation import _merge_historical_candidates  # noqa: E402
from a_share_scanner.historical_ledger import (  # noqa: E402
    LEDGER_MODE,
    HistoricalLedger,
    build_historical_ledger_payload,
    historical_rules_fingerprint,
)
from a_share_scanner.report import _build_html  # noqa: E402
from a_share_scanner.report import write_daily_reports  # noqa: E402
from a_share_scanner.production_runtime import RunManifestStore  # noqa: E402
from a_share_scanner.run_revision import load_run_revision_evidence  # noqa: E402
from a_share_scanner.telegram_delivery import (
    DeliveryState,
    TelegramDelivery,
    derive_receipt_hmac_key,
    receipt_hmac_key_id,
    telegram_html_to_plaintext,
)
import a_share_scanner.production_runtime as runtime  # noqa: E402
from chan_bsp.events import BSP_RULES_REVISION, bsp_event_revision  # noqa: E402


TEST_CHAT_ID = "test-chat"
TEST_CHAT_HASH = hashlib.sha256(TEST_CHAT_ID.encode("utf-8")).hexdigest()
TEST_HMAC_KEY = derive_receipt_hmac_key("test-token")


def _write_isolated_production_overlay(
    tmp_path: Path,
    *,
    telegram_enabled: bool = True,
) -> Path:
    isolated = tmp_path / "production"
    payload = {
        "schema_version": "a_share_production_config_v1",
        "timezone": "Asia/Shanghai",
        "calendar_path": str(isolated / "calendar.json"),
        "cache_root": str(isolated / "cache"),
        "cache_base_level": "5M",
        "expected_cache_inventory": str(isolated / "cache" / "inventory.json"),
        "expected_stock_count": 5018,
        "test_mode": False,
        "universe_path": str(isolated / "universe.csv"),
        "rust_bin": str(isolated / "seg_runner.exe"),
        "state_root": str(isolated / "state"),
        "runtime_root": str(isolated / "runtime"),
        "output_root": str(isolated / "output"),
        "telegram": {
            "enabled": telegram_enabled,
            "config_path": str(isolated / "telegram.json"),
            "delivery_state": str(isolated / "state" / "telegram_delivery.json"),
        },
        "historical_ledger": {
            "enabled": False,
            "path": str(isolated / "state" / "historical_ledger.sqlite"),
        },
        "child_entrypoint": str(supervisor.DEFAULT_CHILD),
        "timeout_seconds": 14400,
        "no_auto_trading": True,
        "causal_observer": {
            "enabled": False,
            "status": "disabled_until_verified_online_prefix_ledger",
        },
    }
    path = isolated / "production.local.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def _child_run_revision(argv: list[object]) -> dict[str, object]:
    evidence_path = Path(
        str(argv[argv.index("--run-revision-evidence") + 1])
    )
    evidence = load_run_revision_evidence(evidence_path)
    return {
        **evidence,
        "worker_validation": {
            "schema_version": "a_share_worker_revision_validation_v1",
            "passed": True,
            "checked_successful_workers": 1,
            "mismatch_count": 0,
            "rule_version": evidence["rule_version"],
            "algorithm_revision": evidence["algorithm_revision"],
            "l0_signal_revision": evidence["l0_signal_revision"],
            "run_revision_id": evidence["run_revision_id"],
        },
    }


def _telegram_ack(text: str, message_id: int = 1) -> dict[str, object]:
    return {
        "ok": True,
        "result": {
            "message_id": message_id,
            "chat": {"id": TEST_CHAT_ID},
            "text": telegram_html_to_plaintext(text),
        },
    }


def _strict_historical_event() -> dict[str, object]:
    event: dict[str, object] = {
        "schema_version": "chan_bsp_event_v1",
        "event_id": "history-e1",
        "symbol": "SH.600000",
        "name": "A",
        "base_level": "5M",
        "target_level": "L1",
        "bsp_family": "second",
        "bsp_type": "2B",
        "bsp_code": "2B",
        "side": "buy",
        "analysis_state": "MORPHOLOGY_CONFIRMED",
        "state": "MORPHOLOGY_CONFIRMED",
        "event_time": "2026-08-03T14:55:00+08:00",
        "event_price": 10.25,
        "formal_bsp": True,
        "is_prospective": False,
        "analysis_lane": "historical_morphology",
        "historical_morphology": {"status": "CONFIRMED"},
        "interval_nesting": {"status": "NOT_REQUIRED"},
        "actionability": {"status": "HISTORICAL_ANALYSIS_ONLY"},
        "trigger": {"status": "NOT_APPLICABLE"},
        "revisions": {"bsp_rules_revision": BSP_RULES_REVISION},
        # The three source containers are part of the production historical
        # morphology schema.  Keep them explicit in the fixture so a real
        # claim cannot be accepted by falling back to another nested block.
        "anchor_first_event": {"critical_source_fingerprint": "src-center-e1"},
        "departure_leg": {"source_fingerprint": "src-leave-e1"},
        "critical_leg": {
            "root_l0_segment_indices": [1],
            "source_fingerprint": "src-critical-e1",
        },
        "as_of": {"root_l0_idx": 3},
        "market_data_date": "2026-08-03",
        "market_data_time": "2026-08-03T15:00:00+08:00",
        "trade_date": "2026-08-03",
    }
    # The official revision intentionally excludes market observation metadata;
    # that metadata is checked independently by the strict validator.
    event["event_revision"] = bsp_event_revision(
        {
            key: value
            for key, value in event.items()
            if key not in {"market_data_date", "market_data_time", "trade_date"}
        }
    )
    return event


def test_repo_production_local_is_not_loaded_implicitly() -> None:
    local_path = ROOT / "rust_core/config/a_share_production.local.json"
    assert local_path.is_file(), "test requires the repository-local production fixture"
    args = _parse_args([])
    supervisor._apply_local_overlay(args)
    assert args.production_local is None
    assert args.production_config_loaded is False


def test_explicit_production_local_still_loads() -> None:
    local_path = ROOT / "rust_core/config/a_share_production.local.json"
    assert local_path.is_file(), "test requires the repository-local production fixture"
    args = _parse_args(["--production-local", str(local_path)])
    supervisor._apply_local_overlay(args)
    assert args.production_config_loaded is True
    assert args.production_local == local_path.resolve()


def test_production_local_locks_child_entrypoint(tmp_path: Path) -> None:
    local_path = ROOT / "rust_core/config/a_share_production.local.json"
    payload = json.loads(local_path.read_text(encoding="utf-8"))
    payload["child_entrypoint"] = "scripts/a_share/legacy_daily_recommendation.py"
    bad_local = tmp_path / "production.local.json"
    bad_local.write_text(json.dumps(payload), encoding="utf-8")

    args = _parse_args(["--production-local", str(bad_local)])
    with pytest.raises(RuntimeError, match="child_entrypoint is locked"):
        supervisor._apply_local_overlay(args)


def test_scoped_startup_skips_pending_latest_success_promotion(
    tmp_path: Path,
    monkeypatch,
) -> None:
    args = _parse_args(
        [
            "--trade-date", "2026-08-01",
            "--runtime-root", str(tmp_path / "runtime"),
            "--state-root", str(tmp_path / "state"),
            "--output-root", str(tmp_path / "output"),
            "--scoped-delivery-validation",
            "--limit", "1",
            "--offset", "0",
        ]
    )
    args.production_config_loaded = True
    args.telegram_enabled = True
    args.historical_ledger_enabled = False
    args.expected_stock_count = 5018
    args.scan_expected_stock_count = 1
    args.production_expected_stock_count = 5018
    args.validation_scope = {
        "mode": "scoped_delivery_validation",
        "offset": 0,
        "limit": 1,
        "scan_expected_stock_count": 1,
        "production_expected_stock_count": 5018,
    }
    args.child_script = supervisor.DEFAULT_CHILD

    monkeypatch.setattr(supervisor, "_apply_local_overlay", lambda _args: None)
    monkeypatch.setattr(
        supervisor,
        "_cache_only_preflight",
        lambda *_args, **_kwargs: ({"passed": True}, {}, {}),
    )
    monkeypatch.setattr(
        supervisor,
        "_promote_succeeded_pending",
        lambda *_args, **_kwargs: pytest.fail(
            "scoped startup must not promote latest_success pending pointers"
        ),
    )
    runtime_root = args.runtime_root
    runtime_root.mkdir(parents=True)
    (runtime_root / "latest_success.stale.pending.json").write_text(
        "{}", encoding="utf-8"
    )

    assert run_supervised(args) == 0
    assert not (runtime_root / "latest_success.json").exists()


def test_non_scoped_production_local_rejects_small_pool(tmp_path: Path) -> None:
    local_path = _write_isolated_production_overlay(tmp_path)
    args = _parse_args(
        [
            "--config", str(tmp_path / "scanner.json"),
            "--production-local", str(local_path),
            "--limit", "1",
        ]
    )
    with pytest.raises(RuntimeError, match="scoped-delivery-validation"):
        supervisor._apply_local_overlay(args)


def test_scoped_no_send_keeps_full_preflight_count_and_disables_ledger(
    tmp_path: Path,
) -> None:
    local_path = _write_isolated_production_overlay(tmp_path)
    args = _parse_args(
        [
            "--config", str(tmp_path / "scanner.json"),
            "--production-local", str(local_path),
            "--scoped-delivery-validation",
            "--no-send",
            "--limit", "1",
            "--offset", "0",
        ]
    )
    supervisor._apply_local_overlay(args)
    assert args.expected_stock_count == 5018
    assert args.scan_expected_stock_count == 1
    assert args.historical_ledger_enabled is False
    assert args.telegram_enabled is True
    assert args.no_send is True
    assert args.validation_scope["limit"] == 1
    assert args.validation_scope["scan_expected_stock_count"] == 1
    assert args.validation_scope["production_expected_stock_count"] == 5018

    disabled_path = _write_isolated_production_overlay(
        tmp_path / "telegram-disabled",
        telegram_enabled=False,
    )
    disabled_args = _parse_args(
        [
            "--config", str(tmp_path / "scanner.json"),
            "--production-local", str(disabled_path),
            "--scoped-delivery-validation",
            "--no-send",
            "--limit", "1",
        ]
    )
    with pytest.raises(RuntimeError, match="telegram.enabled=true"):
        supervisor._apply_local_overlay(disabled_args)


@pytest.mark.parametrize(
    "emit_heartbeat",
    [False, True],
    ids=["started-only", "heartbeat"],
)
def test_scoped_success_uses_supervisor_delivery_without_latest_success(
    tmp_path: Path,
    monkeypatch,
    emit_heartbeat: bool,
) -> None:
    date_root = tmp_path / "runtime" / "2026-07-31"
    output_root = tmp_path / "output"
    captured_argv: list[str] = []
    deliveries: list[dict[str, object]] = []
    validation_scope = {
        "mode": "scoped_delivery_validation",
        "offset": 0,
        "limit": 100,
        "scan_expected_stock_count": 100,
        "production_expected_stock_count": 5018,
        "symbols_sha256": "s" * 64,
    }

    def fake_preflight(_args, *, require_telegram, cache_preflight_path):
        assert require_telegram is True
        cache_preflight_path.write_text("{}", encoding="utf-8")
        return {"checks": {}, "cache_preflight": {}}

    def fake_child(argv, **kwargs):
        captured_argv.extend(str(item) for item in argv)
        run_id = str(argv[argv.index("--run-id") + 1])
        trade_date = str(argv[argv.index("--trade-date") + 1])
        runtime_dir = Path(argv[argv.index("--runtime-dir") + 1]).resolve()
        (runtime_dir / "child_manifest.json").write_text(
            json.dumps(
                {
                    "schema_version": "a_share_production_run_manifest_v3",
                    "run_id": run_id,
                    "trade_date": trade_date,
                    "runtime_dir": str(runtime_dir),
                    "ok": True,
                    "coverage": {
                        "causal_observer_capability": "disabled",
                        "causal_observer_ready": False,
                        "current_second_class_publishable": False,
                        "causal_online_outbox_count": 0,
                    },
                    "validation_scope": dict(validation_scope),
                    "run_revision": _child_run_revision(argv),
                    "files": {},
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        kwargs["on_started"](os.getpid())
        if emit_heartbeat:
            kwargs["heartbeat"]()
        return 0, False

    def fake_delivery(**kwargs):
        deliveries.append(dict(kwargs))
        return {
            "enabled": True,
            "sent": True,
            "uncertain": False,
            "delivery_status": "SENT",
            "run_id": kwargs["run_id"],
            "trade_date": kwargs["trade_date"],
        }

    monkeypatch.setattr(supervisor, "_preflight", fake_preflight)
    monkeypatch.setattr(supervisor, "run_process_with_timeout", fake_child)
    monkeypatch.setattr(
        supervisor,
        "_validate_reports",
        lambda _child, **_kwargs: {
            key: {"path": str(tmp_path / f"{key}.json")}
            for key in supervisor.REQUIRED_REPORT_KEYS
        },
    )
    monkeypatch.setattr(
        supervisor,
        "_validate_disabled_causal_reports",
        lambda **_kwargs: {"json": {"candidates": []}},
    )
    monkeypatch.setattr(
        supervisor,
        "_stage_historical_ledger",
        lambda **_kwargs: None,
    )
    monkeypatch.setattr(
        supervisor,
        "_message_for_delivery",
        lambda *_args, **_kwargs: ("<b>report</b>", "r" * 64),
    )
    monkeypatch.setattr(supervisor, "_deliver_telegram", fake_delivery)
    monkeypatch.setattr(supervisor, "_persist_delivery_outcome", lambda *args, **kwargs: None)

    args = SimpleNamespace(
        calendar=ROOT / "rust_core/config/a_share_trading_calendar_2026.json",
        config=ROOT / "rust_core/config/a_share_daily_scanner.json",
        universe_csv=ROOT / "rust_core/config/a_share_full_universe.csv",
        rust_bin=ROOT / "rust_core/target/release/seg_runner.exe",
        child_script=ROOT / "scripts/a_share/run_daily_recommendation.py",
        runtime_root=tmp_path / "runtime",
        state_root=tmp_path / "state",
        output_root=output_root,
        cache_root=tmp_path / "cache",
        expected_stock_count=5018,
        scan_expected_stock_count=100,
        production_expected_stock_count=5018,
        limit=100,
        offset=0,
        scoped_delivery_validation=True,
        validation_scope=dict(validation_scope),
        expected_cache_inventory=None,
        telegram_config=tmp_path / "telegram.json",
        telegram_enabled=True,
        telegram_state_path=tmp_path / "telegram_delivery.json",
        historical_ledger_enabled=False,
        historical_ledger_bootstrap=False,
        historical_ledger_path=tmp_path / "historical.sqlite",
        historical_ledger_base_generation="",
        historical_ledger_rules_fingerprint="",
        test_mode=False,
        no_send=False,
        timeout_seconds=10,
        heartbeat_seconds=1,
        no_refresh=False,
        cache_base_level="5M",
    )

    assert supervisor._run_open_day(args, trade_date="2026-07-31", date_root=date_root) == 0
    assert captured_argv[captured_argv.index("--expected-stock-count") + 1] == "100"
    assert "--scoped-delivery-validation" in captured_argv
    assert captured_argv[captured_argv.index("--production-expected-stock-count") + 1] == "5018"
    assert "--historical-ledger-enabled" not in captured_argv
    assert len(deliveries) == 1
    assert "SCOPED DELIVERY VALIDATION" in str(deliveries[0]["message"])
    assert not (tmp_path / "runtime" / "latest_success.json").exists()
    assert not list((tmp_path / "runtime").glob("latest_success.*.pending.json"))
    manifest = json.loads(
        (date_root / next(path.name for path in date_root.iterdir()) / "manifest.json").read_text(
            encoding="utf-8"
        )
    )
    assert manifest["status"] == "SUCCEEDED"
    assert manifest["worker_revision_validation"]["passed"] is True
    assert manifest["validation_scope"]["limit"] == 100
    assert manifest["delivery"]["sent"] is True


def test_supervisor_rejects_scoped_child_validation_scope_mismatch() -> None:
    expected = {
        "mode": "scoped_delivery_validation",
        "offset": 0,
        "limit": 2,
        "scan_expected_stock_count": 2,
        "production_expected_stock_count": 5018,
        "symbols_sha256": "a" * 64,
    }
    child = {"validation_scope": {**expected, "symbols_sha256": "b" * 64}}
    args = SimpleNamespace(validation_scope=expected)

    with pytest.raises(supervisor.ArtifactValidationError, match="symbols_sha256"):
        supervisor._validate_scoped_child_validation_scope(child, args)


def test_supervisor_calendar_closed_skips_without_child(tmp_path: Path) -> None:
    args = _parse_args([
        "--trade-date", "2026-08-01",
        "--calendar", str(ROOT / "rust_core/config/a_share_trading_calendar_2026.json"),
        "--runtime-root", str(tmp_path / "runtime"),
        "--state-root", str(tmp_path / "state"),
        "--no-send",
    ])
    assert run_supervised(args) == 0
    manifests = list((tmp_path / "runtime").rglob("manifest.json"))
    assert len(manifests) == 1
    assert '"status": "SKIPPED"' in manifests[0].read_text(encoding="utf-8")


@pytest.mark.parametrize("owner_mode", ["alive", "unknown"])
def test_supervisor_termination_owner_not_verified_dead_never_enters_open_day(
    tmp_path: Path,
    monkeypatch,
    owner_mode: str,
) -> None:
    runtime_root = tmp_path / "runtime"
    source = RunManifestStore(runtime_root / "source" / "manifest.json", run_id="source")
    owner_identity = {
        "pid": 101,
        "identity_verified": True,
        "process_start_marker": "owner-marker",
    }
    child_identity = {
        "pid": 202,
        "identity_verified": True,
        "process_start_marker": "child-marker",
    }
    source.start(
        trade_date="2026-07-31",
        owner_pid=101,
        owner_identity=owner_identity,
        child_pid=202,
        child_identity=child_identity,
    )
    source.finalize(ok=False, status="TERMINATION_UNCONFIRMED", reason="timeout")

    def fake_identity(pid: int) -> dict[str, object]:
        if int(pid) == 101:
            return {
                "pid": 101,
                "alive": owner_mode == "alive",
                "identity_verified": owner_mode == "alive",
                "process_start_marker": "owner-marker",
            }
        if int(pid) == 202:
            return {
                "pid": 202,
                "alive": False,
                "identity_verified": True,
                "process_start_marker": "child-marker",
            }
        return {
            "pid": int(pid),
            "alive": False,
            "identity_verified": True,
            "process_start_marker": str(pid),
        }

    monkeypatch.setattr(runtime, "process_identity", fake_identity)
    monkeypatch.setattr(supervisor, "_apply_local_overlay", lambda _args: None)
    entered_open_day: list[bool] = []

    def record_open_day(*_args, **_kwargs):
        entered_open_day.append(True)
        return 0

    monkeypatch.setattr(supervisor, "_run_open_day", record_open_day)
    args = _parse_args(
        [
            "--trade-date", "2026-07-31",
            "--calendar", str(ROOT / "rust_core/config/a_share_trading_calendar_2026.json"),
            "--runtime-root", str(runtime_root),
            "--state-root", str(tmp_path / "state"),
            "--no-send",
        ]
    )

    assert run_supervised(args) == 2
    assert not entered_open_day
    summary_manifests = [
        path for path in runtime_root.rglob("manifest.json")
        if path != source.path
    ]
    assert len(summary_manifests) == 1
    summary = json.loads(summary_manifests[0].read_text(encoding="utf-8"))
    assert summary["status"] == "FAILED_PREFLIGHT"
    assert summary["reason"] == "TERMINATION_UNCONFIRMED"
    assert summary["termination_summary_record"] is True
    assert str(source.path) in summary["blocker_refs"]


@pytest.mark.skipif(os.name != "nt", reason="Windows OpenProcess identity contract")
def test_supervisor_real_dead_owner_and_child_enters_open_day_after_audit(tmp_path: Path, monkeypatch) -> None:
    processes = [
        subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(0.4)"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        for _ in range(2)
    ]
    try:
        captured: list[dict[str, object]] = []
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline:
            captured = [runtime.process_identity(process.pid) for process in processes]
            if all(
                item.get("alive") is True and item.get("identity_verified") is True
                for item in captured
            ):
                break
            time.sleep(0.01)
        assert len(captured) == 2
        assert all(item.get("alive") is True for item in captured)
        for process in processes:
            process.wait(timeout=3)
            process._handle.Close()  # type: ignore[attr-defined]

        runtime_root = tmp_path / "runtime"
        source = RunManifestStore(runtime_root / "source" / "manifest.json", run_id="source")
        source.start(
            trade_date="2026-07-31",
            owner_pid=processes[0].pid,
            owner_identity=captured[0],
            child_pid=processes[1].pid,
            child_identity=captured[1],
        )
        source.finalize(ok=False, status="TERMINATION_UNCONFIRMED", reason="timeout")

        entered_open_day: list[dict[str, object]] = []
        monkeypatch.setattr(supervisor, "_apply_local_overlay", lambda _args: None)
        monkeypatch.setattr(
            supervisor,
            "_run_open_day",
            lambda _args, **kwargs: entered_open_day.append(kwargs) or 0,
        )
        args = _parse_args(
            [
                "--trade-date", "2026-07-31",
                "--calendar", str(ROOT / "rust_core/config/a_share_trading_calendar_2026.json"),
                "--runtime-root", str(runtime_root),
                "--state-root", str(tmp_path / "state"),
                "--no-send",
            ]
        )
        assert run_supervised(args) == 0
        assert entered_open_day and entered_open_day[0]["trade_date"] == "2026-07-31"
        payload = source.read()
        assert payload is not None
        assert payload["resolution"]["verified_dead"] is True
    finally:
        for process in processes:
            if process.poll() is None:
                process.kill()
                process.wait()
            handle = getattr(process, "_handle", None)
            if handle is not None:
                try:
                    handle.Close()
                except Exception:
                    pass


def test_supervisor_rejects_current_2b_in_sha_validated_candidate_report(tmp_path: Path, monkeypatch) -> None:
    universe = tmp_path / "universe.csv"
    universe.write_text("symbol,name\nsh.600000,A\n", encoding="utf-8")
    cache_dir = tmp_path / "cache" / "5M"
    cache_dir.mkdir(parents=True)
    (cache_dir / "sh_600000.json").write_text(
        json.dumps(
            {
                "symbol": "sh.600000",
                "base_level": "5M",
                "bar_time_semantics": "end",
                "market": "cn_sh_sz",
                "rows": [
                    {
                        "time": "2026-07-30 15:00:00",
                        "open": 10.0,
                        "high": 10.2,
                        "low": 9.9,
                        "close": 10.1,
                        "volume": 1.0,
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    config = tmp_path / "config.json"
    config.write_text("{}", encoding="utf-8")
    rust_bin = tmp_path / "seg_runner.exe"
    rust_bin.write_bytes(b"test")
    child = tmp_path / "child.py"
    child.write_text("# subprocess is monkeypatched in this test\n", encoding="utf-8")

    def fake_child(argv, **kwargs):
        def value(name: str) -> str:
            return str(argv[argv.index(name) + 1])

        run_id = value("--run-id")
        trade_date = value("--trade-date")
        runtime_dir = Path(value("--runtime-dir")).resolve()
        output_dir = Path(value("--output-dir")).resolve()
        runtime_dir.mkdir(parents=True, exist_ok=True)
        output_dir.mkdir(parents=True, exist_ok=True)
        reports = {
            "json": output_dir / "daily_candidates.json",
            "csv": output_dir / "daily_candidates.csv",
            "html": output_dir / "daily_candidates.html",
            "summary": output_dir / "scan_summary.json",
            "results": output_dir / "scan_results.json",
            "failures": output_dir / "scan_failures.csv",
        }
        reports["json"].write_text(
            json.dumps(
                {
                    "schema_version": "a_share_official_bsp_candidates_v1",
                    "trade_date": trade_date,
                    "candidates": [
                        {
                            "bsp_code": "2B",
                            "candidate_bucket": "confirmed",
                            "analysis_lane": "current",
                        }
                    ],
                }
            ),
            encoding="utf-8",
        )
        reports["csv"].write_text("symbol\n", encoding="utf-8")
        reports["html"].write_text("<html>test</html>", encoding="utf-8")
        reports["summary"].write_text(json.dumps({"publishable": True, "meta": {"trade_date": trade_date}}), encoding="utf-8")
        reports["results"].write_text("{}", encoding="utf-8")
        reports["failures"].write_text("symbol,reason\n", encoding="utf-8")
        (runtime_dir / "latest_message.html").write_text("<b>test</b>", encoding="utf-8")
        (runtime_dir / "child_manifest.json").write_text(
            json.dumps(
                {
                    "schema_version": "a_share_production_run_manifest_v3",
                    "run_id": run_id,
                    "trade_date": trade_date,
                    "runtime_dir": str(runtime_dir),
                    "ok": True,
                    "coverage": {
                        "causal_observer_capability": "disabled",
                        "causal_observer_ready": False,
                        "current_second_class_publishable": False,
                        "causal_online_outbox_count": 0,
                    },
                    # Deliberately empty: the supervisor must read the
                    # authoritative SHA-validated daily_candidates.json.
                    "candidates": [],
                    "run_revision": _child_run_revision(argv),
                    "files": {key: str(path) for key, path in reports.items()},
                }
            ),
            encoding="utf-8",
        )
        kwargs["on_started"](os.getpid())
        return 0, False

    monkeypatch.setattr(supervisor, "run_process_with_timeout", fake_child)
    # Keep this injection focused on the post-child causal gate; production
    # overlay validation is covered by its dedicated tests.
    monkeypatch.setattr(supervisor, "_apply_local_overlay", lambda _args: None)
    args = _parse_args(
        [
            "--trade-date", "2026-07-31",
            "--runtime-root", str(tmp_path / "runtime"),
            "--state-root", str(tmp_path / "state"),
            "--output-root", str(tmp_path / "output"),
            "--cache-root", str(tmp_path / "cache"),
            "--universe-csv", str(universe),
            "--config", str(config),
            "--rust-bin", str(rust_bin),
            "--child-script", str(child),
            "--expected-stock-count", "1",
            "--test-mode", "--no-send",
        ]
    )
    args.production_config_loaded = True
    args.telegram_enabled = False
    args.cache_base_level = "5M"
    args.test_mode = True
    result = supervisor.run_supervised(args)
    assert result == 2
    manifests = list((tmp_path / "runtime").rglob("manifest.json"))
    assert len(manifests) == 1
    payload = json.loads(manifests[0].read_text(encoding="utf-8"))
    assert payload["status"] == "FAILED"
    assert payload["reason"] == "causal_current_2b_2s_claim"
    assert not (tmp_path / "runtime" / "latest_success.json").exists()


def test_disabled_causal_gate_rejects_current_results_when_candidates_empty(tmp_path: Path) -> None:
    output = tmp_path / "2026-07-31" / "run"
    output.mkdir(parents=True)
    payloads = {
        "json": {
            "schema_version": "a_share_official_bsp_candidates_v1",
            "trade_date": "2026-07-31",
            "candidates": [],
        },
        "summary": {"publishable": True, "meta": {"trade_date": "2026-07-31"}},
        "results": [{"symbol": "sh.600000", "current_growth_events": [{"bsp_code": "2B"}], "candidates": []}],
    }
    artifacts: dict[str, dict[str, str]] = {}
    for key, payload in payloads.items():
        name = {"json": "daily_candidates.json", "summary": "scan_summary.json", "results": "scan_results.json"}[key]
        path = output / name
        path.write_text(json.dumps(payload), encoding="utf-8")
        artifacts[key] = {"path": str(path)}
    for key, name in (("csv", "daily_candidates.csv"), ("html", "daily_candidates.html"), ("failures", "scan_failures.csv")):
        path = output / name
        path.write_text("", encoding="utf-8")
        artifacts[key] = {"path": str(path)}
    with pytest.raises(Exception, match="current/realtime/causal 2B/2S"):
        supervisor._validate_disabled_causal_reports(
            artifacts=artifacts,
            coverage={
                "causal_observer_capability": "disabled",
                "causal_observer_ready": False,
                "current_second_class_publishable": False,
                "causal_online_outbox_count": 0,
            },
        )


def test_historical_stage_rejects_proposal_tamper_and_report_mismatch(tmp_path: Path) -> None:
    rules = historical_rules_fingerprint()
    ledger_path = tmp_path / "historical.sqlite"
    ledger = HistoricalLedger(ledger_path)
    base_generation = "stage-baseline"
    ledger.bootstrap(
        base_generation=base_generation,
        rules_fingerprint=rules,
        explicit=True,
        no_send=True,
    )
    ledger.propose(
        run_id="stage-bootstrap",
        trade_date="2026-08-02",
        base_generation=base_generation,
        rules_fingerprint=rules,
        events=[],
        coverage_passed=True,
        mode=LEDGER_MODE,
    )
    base_generation = str(
        ledger.commit(
            run_id="stage-bootstrap",
            terminal_status="SUCCEEDED",
            delivery_state="SENT",
        )["generation"]
    )
    event = _strict_historical_event()
    proposal = build_historical_ledger_payload(
        {
            "publishable": True,
            "coverage_gate": {"passed": True},
            "coverage": {"causal_observer_capability": "disabled"},
            "results": [
                {
                    "ok": True,
                    "symbol": "SH.600000",
                    "market_data_date": "2026-08-03",
                    "market_data_time": "2026-08-03T15:00:00+08:00",
                    "historical_morphology_events": [event],
                    "current_growth_events": [],
                }
            ],
        },
        trade_date="2026-08-03",
        run_id="stage-run",
        base_generation=base_generation,
        rules_fingerprint=rules,
    )
    run_dir = tmp_path / "runtime"
    run_dir.mkdir()
    proposal_path = run_dir / "historical_ledger_proposal.json"
    proposal_path.write_text(json.dumps(proposal, ensure_ascii=False), encoding="utf-8")
    report_candidates = _merge_historical_candidates(
        {"candidates": []},
        ledger_rows=ledger.read_events(rules_fingerprint=rules),
        proposal=proposal,
    )
    files = write_daily_reports(
        scan={
            "candidates": report_candidates,
            "results": [],
            "counts": {},
            "analysis_lane_counts": {},
        },
        output_dir=tmp_path / "reports",
        trade_date="2026-08-03",
    )
    # The supervisor verifies the coverage/result artifacts independently of
    # the proposal.  Populate them with the exact scan inputs used to build
    # the proposal rather than relying on report-writer defaults.
    scan_result = {
        "ok": True,
        "symbol": "SH.600000",
        "market_data_date": "2026-08-03",
        "market_data_time": "2026-08-03T15:00:00+08:00",
        "historical_morphology_events": [event],
        "current_growth_events": [],
    }
    Path(files["summary"]).write_text(
        json.dumps(
            {
                "publishable": True,
                "coverage_gate": proposal["coverage_gate"],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    Path(files["results"]).write_text(
        json.dumps([scan_result], ensure_ascii=False),
        encoding="utf-8",
    )
    import hashlib

    child = {
        "run_id": "stage-run",
        "trade_date": "2026-08-03",
        "historical_ledger": {
            "proposal_path": str(proposal_path),
            "proposal_sha256": hashlib.sha256(proposal_path.read_bytes()).hexdigest(),
            "semantic_digest": proposal["proposal_digest"],
            # The child manifest binds the complete proposal metadata; a
            # filename/hash alone is not sufficient to authorize staging.
            **{
                field: proposal[field]
                for field in (
                    "schema_version",
                    "mode",
                    "base_generation",
                    "rules_fingerprint",
                    "event_count",
                    "current_growth_isolated",
                    "proposal_digest",
                    "digest_schema_version",
                    "coverage_digest",
                    "causal_observer_capability",
                )
            },
        },
    }
    args = SimpleNamespace(
        telegram_bot_token="test-token",
        historical_ledger_enabled=True,
        historical_ledger_path=ledger_path,
        historical_ledger_base_generation=base_generation,
        historical_ledger_rules_fingerprint=rules,
        historical_ledger_bootstrap=False,
        no_send=True,
        state_root=tmp_path,
    )
    artifacts = {
        key: {"path": files[key]}
        for key in ("json", "summary", "results")
    }
    staged = supervisor._stage_historical_ledger(
        args=args,
        child=child,
        run_dir=run_dir,
        coverage=proposal["coverage_snapshot"],
        artifacts=artifacts,
    )
    assert staged and staged["state"] == "PROPOSED"

    # Updating only the file hash cannot make a changed raw claim valid: the
    # normalized claim fingerprint and proposal digest are independently checked.
    tampered = json.loads(proposal_path.read_text(encoding="utf-8"))
    tampered["events"][0]["raw"]["name"] = "TAMPERED"
    proposal_path.write_text(json.dumps(tampered, ensure_ascii=False), encoding="utf-8")
    child["historical_ledger"]["proposal_sha256"] = hashlib.sha256(
        proposal_path.read_bytes()
    ).hexdigest()
    with pytest.raises(Exception, match="event_revision mismatch|claim_fingerprint|digest mismatch"):
        supervisor._stage_historical_ledger(
            args=args,
            child=child,
            run_dir=run_dir,
            coverage=proposal["coverage_snapshot"],
            artifacts=artifacts,
        )

    # Restore a valid proposal and poison only the canonical JSON report.  The
    # supervisor must reject the field mismatch before a terminal commit.
    proposal_path.write_text(json.dumps(proposal, ensure_ascii=False), encoding="utf-8")
    child["historical_ledger"]["proposal_sha256"] = hashlib.sha256(
        proposal_path.read_bytes()
    ).hexdigest()
    report_path = Path(files["json"])
    report = json.loads(report_path.read_text(encoding="utf-8"))
    report["candidates"][0]["historical_claim_revision"] = "tampered-claim"
    report_path.write_text(json.dumps(report, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(Exception, match="historical report field mismatch"):
        supervisor._stage_historical_ledger(
            args=args,
            child=child,
            run_dir=run_dir,
            coverage=proposal["coverage_snapshot"],
            artifacts=artifacts,
        )


def test_stage_freezes_same_identity_baseline_while_appending_revision_observation(
    tmp_path: Path,
) -> None:
    """A legal r2 observation must not replace the report's frozen r1 row."""

    ledger_path = tmp_path / "historical.sqlite"
    ledger, generation, rules = _ledger_with_completed_bootstrap(ledger_path)
    r1 = _strict_historical_event()
    # Include explicit market/first-observation metadata in the committed
    # baseline so the report identity check has no fallback fields.
    r1.update(
        {
            "market_data_date": "2026-08-03",
            "market_data_time": "2026-08-03T15:00:00+08:00",
            "trade_date": "2026-08-03",
            "first_observed_trade_date": "2026-08-03",
            "first_observed_at": "2026-08-03T15:00:00+08:00",
            "first_observed_market_data_time": "2026-08-03T15:00:00+08:00",
        }
    )
    ledger.propose(
        run_id="baseline-r1",
        trade_date="2026-08-03",
        base_generation=generation,
        rules_fingerprint=rules,
        events=[r1],
        coverage_passed=True,
    )
    generation = str(
        ledger.commit(
            run_id="baseline-r1",
            terminal_status="SUCCEEDED",
            delivery_state="SENT",
        )["generation"]
    )
    r2 = dict(r1, name="A-revised")
    r2["event_revision"] = bsp_event_revision(
        {
            key: value
            for key, value in r2.items()
            if key
            not in {
                "market_data_date",
                "market_data_time",
                "trade_date",
                "first_observed_trade_date",
                "first_observed_at",
                "first_observed_market_data_time",
            }
        }
    )
    scan_result = {
        "ok": True,
        "symbol": "SH.600000",
        "market_data_date": "2026-08-03",
        "market_data_time": "2026-08-03T15:00:00+08:00",
        "historical_morphology_events": [r2],
        "current_growth_events": [],
    }
    proposal = build_historical_ledger_payload(
        {
            "publishable": True,
            "coverage_gate": {"passed": True},
            "coverage": {"causal_observer_capability": "disabled"},
            "results": [scan_result],
        },
        trade_date="2026-08-03",
        run_id="revision-r2",
        base_generation=generation,
        rules_fingerprint=rules,
    )
    run_dir = tmp_path / "runtime" / "revision-r2"
    run_dir.mkdir(parents=True)
    proposal_path = run_dir / "historical_ledger_proposal.json"
    proposal_path.write_text(json.dumps(proposal, ensure_ascii=False), encoding="utf-8")
    rows = _merge_historical_candidates(
        {"candidates": []},
        ledger_rows=ledger.read_events(rules_fingerprint=rules),
        proposal=proposal,
        trade_date="2026-08-03",
    )
    assert len(rows) == 1
    assert rows[0]["event_revision"] == r1["event_revision"]
    assert rows[0]["name"] == "A"
    files = write_daily_reports(
        scan={
            "candidates": rows,
            "results": [],
            "counts": {},
            "analysis_lane_counts": {},
        },
        output_dir=tmp_path / "reports",
        trade_date="2026-08-03",
    )
    Path(files["summary"]).write_text(
        json.dumps(
            {"publishable": True, "coverage_gate": proposal["coverage_gate"]},
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    Path(files["results"]).write_text(
        json.dumps([scan_result], ensure_ascii=False),
        encoding="utf-8",
    )
    import hashlib

    child = {
        "run_id": "revision-r2",
        "trade_date": "2026-08-03",
        "historical_ledger": {
            "proposal_path": str(proposal_path),
            "proposal_sha256": hashlib.sha256(proposal_path.read_bytes()).hexdigest(),
            "semantic_digest": proposal["semantic_digest"],
            **{
                field: proposal[field]
                for field in (
                    "schema_version",
                    "mode",
                    "base_generation",
                    "rules_fingerprint",
                    "event_count",
                    "current_growth_isolated",
                    "proposal_digest",
                    "digest_schema_version",
                    "coverage_digest",
                    "causal_observer_capability",
                )
            },
        },
    }
    args = SimpleNamespace(
        telegram_bot_token="test-token",
        historical_ledger_enabled=True,
        historical_ledger_path=ledger_path,
        historical_ledger_base_generation=generation,
        historical_ledger_rules_fingerprint=rules,
        historical_ledger_bootstrap=False,
        no_send=True,
        state_root=tmp_path,
    )
    artifacts = {
        key: {"path": files[key]}
        for key in ("json", "summary", "results")
    }
    staged = supervisor._stage_historical_ledger(
        args=args,
        child=child,
        run_dir=run_dir,
        coverage=proposal["coverage_snapshot"],
        artifacts=artifacts,
    )
    assert staged and staged["state"] == "PROPOSED"
    # A replacement report row cannot change the frozen 2B/buy/10 identity to
    # 1S/sell/999 merely because the proposal carries a legal r2 observation.
    report_path = Path(files["json"])
    tampered_report = json.loads(report_path.read_text(encoding="utf-8"))
    tampered_report["candidates"][0].update(
        {"bsp_code": "1S", "side": "sell", "event_price": 999}
    )
    report_path.write_text(
        json.dumps(tampered_report, ensure_ascii=False), encoding="utf-8"
    )
    with pytest.raises(Exception, match="historical report field mismatch"):
        supervisor._stage_historical_ledger(
            args=args,
            child=child,
            run_dir=run_dir,
            coverage=proposal["coverage_snapshot"],
            artifacts=artifacts,
        )
    # Restore the canonical r1 report before the terminal commit.
    canonical_report = json.loads(report_path.read_text(encoding="utf-8"))
    canonical_report["candidates"][0].update(
        {"bsp_code": "2B", "side": "buy", "event_price": 10.25}
    )
    report_path.write_text(
        json.dumps(canonical_report, ensure_ascii=False), encoding="utf-8"
    )
    committed = ledger.commit(
        run_id="revision-r2",
        terminal_status="SUCCEEDED",
        delivery_state="SENT",
    )
    assert committed["observation_count"] == 1
    stored = ledger.read_events(rules_fingerprint=rules)
    assert len(stored) == 1
    assert stored[0]["event_revision"] == r1["event_revision"]
    assert stored[0]["raw"]["name"] == "A"

def _ledger_with_completed_bootstrap(path: Path, generation: str = "seed") -> tuple[HistoricalLedger, str, str]:
    """Return a real-rule ledger and its post-bootstrap CAS generation."""

    rules = historical_rules_fingerprint()
    ledger = HistoricalLedger(path)
    ledger.bootstrap(
        base_generation=generation,
        rules_fingerprint=rules,
        explicit=True,
        no_send=True,
    )
    ledger.propose(
        run_id="fixture-bootstrap",
        trade_date="2026-08-02",
        base_generation=generation,
        rules_fingerprint=rules,
        events=[],
        coverage_passed=True,
        mode=LEDGER_MODE,
    )
    committed = ledger.commit(
        run_id="fixture-bootstrap",
        terminal_status="SUCCEEDED",
        delivery_state="SENT",
    )
    return ledger, str(committed["generation"]), rules


def _write_failed_ledger_manifest(
    runtime_root: Path,
    *,
    run_id: str,
    ledger_path: Path,
    state: str = "PROPOSED",
    delivery: dict[str, object] | None = None,
    status: str = "FAILED",
) -> None:
    path = runtime_root / "2026-08-03" / run_id
    path.mkdir(parents=True)
    (path / "manifest.json").write_text(
        json.dumps(
            {
                "run_id": run_id,
                "trade_date": "2026-08-03",
                "status": status,
                **({"delivery": delivery} if delivery is not None else {}),
                "historical_ledger": {
                    "state": state,
                    "path": str(ledger_path),
                    "run_id": run_id,
                    "trade_date": "2026-08-03",
                    "kind": "a_share_daily_report",
                },
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )



def _strict_delivery_summary(
    state_path: Path,
    *,
    run_id: str,
    trade_date: str = "2026-08-03",
    report_sha256: str = "report-sha",
    chat_hash: str = TEST_CHAT_HASH,
    digest: str = "digest-1",
) -> dict[str, object]:
    payload = json.loads(state_path.read_text(encoding="utf-8"))
    records = list(payload["deliveries"].values())
    assert records
    records.sort(key=lambda item: int(item["chunk_index"]))
    return {
        "enabled": True,
        "trade_date": trade_date,
        "run_id": run_id,
        "kind": "a_share_daily_report",
        "report_sha256": report_sha256,
        "message_sha256": report_sha256,
        "chat_hash": chat_hash,
        "provider_key_id": records[0].get("provider_key_id", ""),
        "provider_chat_hash": records[0].get("provider_chat_hash", chat_hash),
        "canonical_reports_digest": digest,
        "chunk_count": len(records),
        "delivery_status": "SENT",
        "receipt_keys": [record["delivery_key"] for record in records],
        "receipt_chunks": [
            {
                "delivery_key": record["delivery_key"],
                "chunk_index": record["chunk_index"],
                "chunk_sha256": record["chunk_sha256"],
                "expected_plaintext_sha256": record["expected_plaintext_sha256"],
            }
            for record in records
        ],
    }


def test_supervisor_recovery_missing_delivery_never_abandons_proposal(
    tmp_path: Path,
) -> None:
    ledger_path = tmp_path / "historical.sqlite"
    ledger, generation, rules = _ledger_with_completed_bootstrap(ledger_path)
    event = _strict_historical_event()
    ledger.propose(
        run_id="missing-delivery",
        trade_date="2026-08-03",
        base_generation=generation,
        rules_fingerprint=rules,
        events=[event],
        coverage_passed=True,
    )
    runtime_root = tmp_path / "runtime"
    _write_failed_ledger_manifest(
        runtime_root,
        run_id="missing-delivery",
        ledger_path=ledger_path,
    )
    args = SimpleNamespace(
        telegram_bot_token="test-token",
        historical_ledger_enabled=True,
        historical_ledger_path=ledger_path,
        state_root=tmp_path,
        runtime_root=runtime_root,
        no_send=True,
        telegram_enabled=True,
    )
    recovered = supervisor._recover_historical_ledger_failures(args)
    assert recovered and recovered[0]["status"] == "DELIVERY_UNCERTAIN"
    assert ledger.run("missing-delivery")["terminal_status"] == "DELIVERY_UNCERTAIN"



@pytest.mark.parametrize("manifest_status", ["FAILED", "SUCCEEDED"])
def test_supervisor_recovery_enabled_false_without_reason_is_uncertain(
    tmp_path: Path,
    manifest_status: str,
) -> None:
    ledger_path = tmp_path / "historical.sqlite"
    ledger, generation, rules = _ledger_with_completed_bootstrap(ledger_path)
    event = _strict_historical_event()
    run_id = f"false-without-reason-{manifest_status.lower()}"
    ledger.propose(
        run_id=run_id,
        trade_date="2026-08-03",
        base_generation=generation,
        rules_fingerprint=rules,
        events=[event],
        coverage_passed=True,
    )
    runtime_root = tmp_path / "runtime"
    _write_failed_ledger_manifest(
        runtime_root,
        run_id=run_id,
        ledger_path=ledger_path,
        status=manifest_status,
        delivery={"enabled": False},
    )
    args = SimpleNamespace(
        telegram_bot_token="test-token",
        historical_ledger_enabled=True,
        historical_ledger_path=ledger_path,
        state_root=tmp_path,
        runtime_root=runtime_root,
        no_send=True,
        telegram_enabled=True,
    )
    recovered = (
        supervisor._recover_historical_ledger_failures(args)
        if manifest_status == "FAILED"
        else supervisor._recover_historical_ledger_successes(args)
    )
    assert recovered and recovered[0]["status"] == "DELIVERY_UNCERTAIN"
    assert ledger.run(run_id)["terminal_status"] == "DELIVERY_UNCERTAIN"


@pytest.mark.parametrize(
    "mutation",
    ["digest", "report_sha", "chat", "chunk_count", "gap", "duplicate", "reordered"],
)
def test_supervisor_recovery_strict_receipt_mutations_are_uncertain(
    tmp_path: Path,
    mutation: str,
) -> None:
    ledger_path = tmp_path / "historical.sqlite"
    ledger, generation, rules = _ledger_with_completed_bootstrap(ledger_path)
    event = _strict_historical_event()
    run_id = f"receipt-mutation-{mutation}"
    ledger.propose(
        run_id=run_id,
        trade_date="2026-08-03",
        base_generation=generation,
        rules_fingerprint=rules,
        events=[event],
        coverage_passed=True,
    )
    telegram_state = tmp_path / "telegram_delivery.json"
    TelegramDelivery(telegram_state).deliver(
        trade_date="2026-08-03",
        run_id=run_id,
        message="x" * 5000,
        send=_telegram_ack,
        target_chat_id=TEST_CHAT_ID,
        provider_hmac_key=TEST_HMAC_KEY,
        report_sha256="report-sha",
        chat_hash=TEST_CHAT_HASH,
        canonical_reports_digest="digest-1",
    )
    delivery = _strict_delivery_summary(
        telegram_state,
        run_id=run_id,
        report_sha256="report-sha",
        chat_hash=TEST_CHAT_HASH,
        digest="digest-1",
    )
    if mutation == "digest":
        delivery["canonical_reports_digest"] = "other-digest"
    elif mutation == "report_sha":
        delivery["report_sha256"] = "other-report"
        delivery["message_sha256"] = "other-report"
    elif mutation == "chat":
        delivery["chat_hash"] = "other-chat"
    elif mutation == "chunk_count":
        delivery["chunk_count"] = 0
        delivery["receipt_keys"] = []
        delivery["receipt_chunks"] = []
    elif mutation in {"gap", "duplicate"}:
        state = json.loads(telegram_state.read_text(encoding="utf-8"))
        records = sorted(state["deliveries"].values(), key=lambda item: int(item["chunk_index"]))
        assert len(records) >= 2
        records[1]["chunk_index"] = 2 if mutation == "gap" else 0
        state["deliveries"][records[1]["delivery_key"]] = records[1]
        telegram_state.write_text(json.dumps(state), encoding="utf-8")
    elif mutation == "reordered":
        assert len(delivery["receipt_keys"]) >= 2
        delivery["receipt_keys"] = list(reversed(delivery["receipt_keys"]))
        delivery["receipt_chunks"] = list(reversed(delivery["receipt_chunks"]))
    runtime_root = tmp_path / "runtime"
    _write_failed_ledger_manifest(
        runtime_root,
        run_id=run_id,
        ledger_path=ledger_path,
        delivery=delivery,
    )
    # Strict verification also needs the message hash from the COMPLETING
    # transition; a failed pointer fixture must carry the same immutable value.
    manifest_path = runtime_root / "2026-08-03" / run_id / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["message_sha256"] = "report-sha"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    args = SimpleNamespace(
        telegram_bot_token="test-token",
        historical_ledger_enabled=True,
        historical_ledger_path=ledger_path,
        telegram_state_path=telegram_state,
        state_root=tmp_path,
        runtime_root=runtime_root,
    )
    recovered = supervisor._recover_historical_ledger_failures(args)
    assert recovered and recovered[0]["status"] == "DELIVERY_UNCERTAIN"
    assert ledger.run(run_id)["terminal_status"] == "DELIVERY_UNCERTAIN"



def test_no_send_summary_without_keys_cannot_hide_sent_store_record(
    tmp_path: Path,
) -> None:
    ledger_path = tmp_path / "historical.sqlite"
    ledger, generation, rules = _ledger_with_completed_bootstrap(ledger_path)
    event = _strict_historical_event()
    run_id = "no-send-summary-hides-sent"
    ledger.propose(
        run_id=run_id,
        trade_date="2026-08-03",
        base_generation=generation,
        rules_fingerprint=rules,
        events=[event],
        coverage_passed=True,
    )
    telegram_state = tmp_path / "telegram_delivery.json"
    TelegramDelivery(telegram_state).deliver(
        trade_date="2026-08-03",
        run_id=run_id,
        message="<b>sent</b>",
        send=_telegram_ack,
        target_chat_id=TEST_CHAT_ID,
        provider_hmac_key=TEST_HMAC_KEY,
        report_sha256="report-sha",
        chat_hash=TEST_CHAT_HASH,
        canonical_reports_digest="digest-1",
    )
    runtime_root = tmp_path / "runtime"
    _write_failed_ledger_manifest(
        runtime_root,
        run_id=run_id,
        ledger_path=ledger_path,
        delivery={"enabled": False, "reason": "no_send", "receipt_keys": []},
    )
    args = SimpleNamespace(
        telegram_bot_token="test-token",
        historical_ledger_enabled=True,
        historical_ledger_path=ledger_path,
        telegram_state_path=telegram_state,
        state_root=tmp_path,
        runtime_root=runtime_root,
        no_send=True,
        telegram_enabled=True,
    )
    recovered = supervisor._recover_historical_ledger_failures(args)
    assert recovered and recovered[0]["status"] == "DELIVERY_UNCERTAIN"
    assert ledger.run(run_id)["terminal_status"] == "DELIVERY_UNCERTAIN"


def test_unreadable_store_blocks_no_send_abandon(
    tmp_path: Path,
) -> None:
    ledger_path = tmp_path / "historical.sqlite"
    ledger, generation, rules = _ledger_with_completed_bootstrap(ledger_path)
    event = _strict_historical_event()
    run_id = "unreadable-store"
    ledger.propose(
        run_id=run_id,
        trade_date="2026-08-03",
        base_generation=generation,
        rules_fingerprint=rules,
        events=[event],
        coverage_passed=True,
    )
    telegram_state = tmp_path / "telegram_delivery.json"
    telegram_state.write_text("{not-json", encoding="utf-8")
    runtime_root = tmp_path / "runtime"
    _write_failed_ledger_manifest(
        runtime_root,
        run_id=run_id,
        ledger_path=ledger_path,
        delivery={"enabled": False, "reason": "no_send", "receipt_keys": []},
    )
    args = SimpleNamespace(
        telegram_bot_token="test-token",
        historical_ledger_enabled=True,
        historical_ledger_path=ledger_path,
        telegram_state_path=telegram_state,
        state_root=tmp_path,
        runtime_root=runtime_root,
        no_send=True,
        telegram_enabled=True,
    )
    recovered = supervisor._recover_historical_ledger_failures(args)
    assert recovered and recovered[0]["status"] == "DELIVERY_UNCERTAIN"
    assert ledger.run(run_id)["terminal_status"] == "DELIVERY_UNCERTAIN"


def test_prepared_store_record_blocks_no_send_abandon(
    tmp_path: Path,
) -> None:
    ledger_path = tmp_path / "historical.sqlite"
    ledger, generation, rules = _ledger_with_completed_bootstrap(ledger_path)
    event = _strict_historical_event()
    run_id = "prepared-store"
    ledger.propose(
        run_id=run_id,
        trade_date="2026-08-03",
        base_generation=generation,
        rules_fingerprint=rules,
        events=[event],
        coverage_passed=True,
    )
    telegram_state = tmp_path / "telegram_delivery.json"
    TelegramDelivery(telegram_state).deliver(
        trade_date="2026-08-03",
        run_id=run_id,
        message="<b>prepared</b>",
        send=_telegram_ack,
        target_chat_id=TEST_CHAT_ID,
        provider_hmac_key=TEST_HMAC_KEY,
        report_sha256="report-sha",
        chat_hash=TEST_CHAT_HASH,
        canonical_reports_digest="digest-1",
    )
    state = json.loads(telegram_state.read_text(encoding="utf-8"))
    record = next(iter(state["deliveries"].values()))
    record["state"] = DeliveryState.PREPARED.value
    telegram_state.write_text(json.dumps(state), encoding="utf-8")
    runtime_root = tmp_path / "runtime"
    _write_failed_ledger_manifest(
        runtime_root,
        run_id=run_id,
        ledger_path=ledger_path,
        delivery={"enabled": False, "reason": "no_send", "receipt_keys": []},
    )
    args = SimpleNamespace(
        telegram_bot_token="test-token",
        historical_ledger_enabled=True,
        historical_ledger_path=ledger_path,
        telegram_state_path=telegram_state,
        state_root=tmp_path,
        runtime_root=runtime_root,
        no_send=True,
        telegram_enabled=True,
    )
    recovered = supervisor._recover_historical_ledger_failures(args)
    assert recovered and recovered[0]["status"] == "DELIVERY_UNCERTAIN"
    assert ledger.run(run_id)["terminal_status"] == "DELIVERY_UNCERTAIN"


def test_abandoned_late_strict_sent_is_uncertain_without_commit(
    tmp_path: Path,
) -> None:
    ledger_path = tmp_path / "historical.sqlite"
    ledger, generation, rules = _ledger_with_completed_bootstrap(ledger_path)
    event = _strict_historical_event()
    run_id = "abandoned-late-sent"
    ledger.propose(
        run_id=run_id,
        trade_date="2026-08-03",
        base_generation=generation,
        rules_fingerprint=rules,
        events=[event],
        coverage_passed=True,
        provider_key_id=receipt_hmac_key_id(TEST_HMAC_KEY),
        provider_chat_hash=TEST_CHAT_HASH,
    )
    ledger.abandon(run_id, reason="simulated pre-receipt cleanup")
    telegram_state = tmp_path / "telegram_delivery.json"
    TelegramDelivery(telegram_state).deliver(
        trade_date="2026-08-03",
        run_id=run_id,
        message="<b>late sent</b>",
        send=_telegram_ack,
        target_chat_id=TEST_CHAT_ID,
        provider_hmac_key=TEST_HMAC_KEY,
        report_sha256="report-sha",
        chat_hash=TEST_CHAT_HASH,
        canonical_reports_digest="digest-1",
    )
    delivery = _strict_delivery_summary(telegram_state, run_id=run_id)
    runtime_root = tmp_path / "runtime"
    _write_failed_ledger_manifest(
        runtime_root,
        run_id=run_id,
        ledger_path=ledger_path,
        status="ABANDONED",
        delivery=delivery,
    )
    manifest_path = runtime_root / "2026-08-03" / run_id / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["message_sha256"] = "report-sha"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    args = SimpleNamespace(
        telegram_bot_token="test-token",
        historical_ledger_enabled=True,
        historical_ledger_path=ledger_path,
        telegram_state_path=telegram_state,
        state_root=tmp_path,
        runtime_root=runtime_root,
    )
    recovered = supervisor._recover_historical_ledger_failures(args)
    assert recovered and recovered[0]["status"] == "DELIVERY_UNCERTAIN"
    assert ledger.run(run_id)["terminal_status"] == "DELIVERY_UNCERTAIN"
    audit = ledger.recovery_audit(run_id)
    assert any(
        item["from_status"] == "ABANDONED"
        and item["to_status"] == "DELIVERY_UNCERTAIN"
        and item["audit_type"] == "LATE_DELIVERY_PROOF_REJECTED"
        for item in audit
    )
    assert supervisor._recover_historical_ledger_failures(args) == []


@pytest.mark.parametrize("mutation", ["missing_receipt_chunks", "missing_chunk_sha"])
def test_strict_receipt_chunks_and_hashes_are_mandatory(
    tmp_path: Path,
    mutation: str,
) -> None:
    ledger_path = tmp_path / "historical.sqlite"
    ledger, generation, rules = _ledger_with_completed_bootstrap(ledger_path)
    event = _strict_historical_event()
    run_id = f"strict-receipt-{mutation}"
    ledger.propose(
        run_id=run_id,
        trade_date="2026-08-03",
        base_generation=generation,
        rules_fingerprint=rules,
        events=[event],
        coverage_passed=True,
    )
    telegram_state = tmp_path / "telegram_delivery.json"
    TelegramDelivery(telegram_state).deliver(
        trade_date="2026-08-03",
        run_id=run_id,
        message="<b>strict receipt</b>",
        send=_telegram_ack,
        target_chat_id=TEST_CHAT_ID,
        provider_hmac_key=TEST_HMAC_KEY,
        report_sha256="report-sha",
        chat_hash=TEST_CHAT_HASH,
        canonical_reports_digest="digest-1",
    )
    delivery = _strict_delivery_summary(telegram_state, run_id=run_id)
    if mutation == "missing_receipt_chunks":
        delivery.pop("receipt_chunks")
    else:
        state = json.loads(telegram_state.read_text(encoding="utf-8"))
        record = next(iter(state["deliveries"].values()))
        record["chunk_sha256"] = ""
        telegram_state.write_text(json.dumps(state), encoding="utf-8")
    runtime_root = tmp_path / "runtime"
    _write_failed_ledger_manifest(
        runtime_root,
        run_id=run_id,
        ledger_path=ledger_path,
        delivery=delivery,
    )
    manifest_path = runtime_root / "2026-08-03" / run_id / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["message_sha256"] = "report-sha"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    args = SimpleNamespace(
        telegram_bot_token="test-token",
        historical_ledger_enabled=True,
        historical_ledger_path=ledger_path,
        telegram_state_path=telegram_state,
        state_root=tmp_path,
        runtime_root=runtime_root,
    )
    recovered = supervisor._recover_historical_ledger_failures(args)
    assert recovered and recovered[0]["status"] == "DELIVERY_UNCERTAIN"
    assert ledger.run(run_id)["terminal_status"] == "DELIVERY_UNCERTAIN"


def test_abandoned_late_sent_after_generation_advance_is_terminal_audit(
    tmp_path: Path,
) -> None:
    ledger_path = tmp_path / "historical.sqlite"
    ledger, generation, rules = _ledger_with_completed_bootstrap(ledger_path)
    run_id = "stale-late-sent"
    ledger.propose(
        run_id=run_id,
        trade_date="2026-08-03",
        base_generation=generation,
        rules_fingerprint=rules,
        events=[_strict_historical_event()],
        coverage_passed=True,
        provider_key_id=receipt_hmac_key_id(TEST_HMAC_KEY),
        provider_chat_hash=TEST_CHAT_HASH,
    )
    ledger.abandon(run_id, reason="stale generation fixture")
    ledger.propose(
        run_id="replacement-run",
        trade_date="2026-08-03",
        base_generation=generation,
        rules_fingerprint=rules,
        events=[],
        coverage_passed=True,
    )
    ledger.commit(run_id="replacement-run", terminal_status="SUCCEEDED", delivery_state="SENT")
    telegram_state = tmp_path / "telegram_delivery.json"
    TelegramDelivery(telegram_state).deliver(
        trade_date="2026-08-03",
        run_id=run_id,
        message="late",
        send=_telegram_ack,
        target_chat_id=TEST_CHAT_ID,
        provider_hmac_key=TEST_HMAC_KEY,
        report_sha256="report-sha",
        chat_hash=TEST_CHAT_HASH,
        canonical_reports_digest="digest-1",
    )
    delivery = _strict_delivery_summary(telegram_state, run_id=run_id)
    runtime_root = tmp_path / "runtime"
    _write_failed_ledger_manifest(
        runtime_root,
        run_id=run_id,
        ledger_path=ledger_path,
        status="ABANDONED",
        delivery=delivery,
    )
    manifest_path = runtime_root / "2026-08-03" / run_id / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["message_sha256"] = "report-sha"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    args = SimpleNamespace(
        telegram_bot_token="test-token",
        historical_ledger_enabled=True,
        historical_ledger_path=ledger_path,
        telegram_state_path=telegram_state,
        state_root=tmp_path,
        runtime_root=runtime_root,
    )
    recovered = supervisor._recover_historical_ledger_failures(args)
    assert recovered and recovered[0]["status"] == "DELIVERY_UNCERTAIN"
    assert ledger.run(run_id)["terminal_status"] == "DELIVERY_UNCERTAIN"
    audit = ledger.recovery_audit(run_id)[-1]
    assert audit["audit_type"] == "LATE_DELIVERY_PROOF_REJECTED"
    assert "manual resolution" in str(audit["reason"])
    assert supervisor._recover_historical_ledger_failures(args) == []


@pytest.mark.parametrize("field", ["trade_date", "kind"])
def test_same_run_store_identity_conflict_cannot_be_ignored_or_abandoned(
    tmp_path: Path,
    field: str,
) -> None:
    ledger_path = tmp_path / "historical.sqlite"
    ledger, generation, rules = _ledger_with_completed_bootstrap(ledger_path)
    run_id = f"scope-conflict-{field}"
    ledger.propose(
        run_id=run_id,
        trade_date="2026-08-03",
        base_generation=generation,
        rules_fingerprint=rules,
        events=[_strict_historical_event()],
        coverage_passed=True,
    )
    telegram_state = tmp_path / "telegram_delivery.json"
    TelegramDelivery(telegram_state).deliver(
        trade_date="2026-08-03",
        run_id=run_id,
        message="scope",
        send=_telegram_ack,
        target_chat_id=TEST_CHAT_ID,
        provider_hmac_key=TEST_HMAC_KEY,
        report_sha256="report-sha",
        chat_hash=TEST_CHAT_HASH,
        canonical_reports_digest="digest-1",
    )
    state = json.loads(telegram_state.read_text(encoding="utf-8"))
    record = next(iter(state["deliveries"].values()))
    record[field] = "wrong-date" if field == "trade_date" else "wrong-kind"
    telegram_state.write_text(json.dumps(state), encoding="utf-8")
    runtime_root = tmp_path / "runtime"
    _write_failed_ledger_manifest(
        runtime_root,
        run_id=run_id,
        ledger_path=ledger_path,
        delivery={
            "enabled": False,
            "reason": "no_send",
            "run_id": run_id,
            "trade_date": "2026-08-03",
            "kind": "a_share_daily_report",
        },
    )
    args = SimpleNamespace(
        telegram_bot_token="test-token",
        historical_ledger_enabled=True,
        historical_ledger_path=ledger_path,
        telegram_state_path=telegram_state,
        state_root=tmp_path,
        runtime_root=runtime_root,
        no_send=True,
        telegram_enabled=True,
    )
    recovered = supervisor._recover_historical_ledger_failures(args)
    assert recovered and recovered[0]["status"] == "DELIVERY_UNCERTAIN"
    assert ledger.run(run_id)["terminal_status"] == "DELIVERY_UNCERTAIN"


def test_manifest_trade_date_tamper_is_uncertain(tmp_path: Path) -> None:
    ledger_path = tmp_path / "historical.sqlite"
    ledger, generation, rules = _ledger_with_completed_bootstrap(ledger_path)
    run_id = "manifest-date-tamper"
    ledger.propose(
        run_id=run_id,
        trade_date="2026-08-03",
        base_generation=generation,
        rules_fingerprint=rules,
        events=[_strict_historical_event()],
        coverage_passed=True,
    )
    runtime_root = tmp_path / "runtime"
    _write_failed_ledger_manifest(
        runtime_root,
        run_id=run_id,
        ledger_path=ledger_path,
        delivery={
            "enabled": False,
            "reason": "no_send",
            "run_id": run_id,
            "trade_date": "2026-08-03",
            "kind": "a_share_daily_report",
        },
    )
    manifest_path = runtime_root / "2026-08-03" / run_id / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["trade_date"] = "2026-08-04"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    args = SimpleNamespace(
        telegram_bot_token="test-token",
        historical_ledger_enabled=True,
        historical_ledger_path=ledger_path,
        state_root=tmp_path,
        runtime_root=runtime_root,
        no_send=True,
        telegram_enabled=True,
    )
    recovered = supervisor._recover_historical_ledger_failures(args)
    assert recovered and recovered[0]["status"] == "DELIVERY_UNCERTAIN"
    assert ledger.run(run_id)["terminal_status"] == "DELIVERY_UNCERTAIN"


def test_supervisor_recovery_adopted_new_run_commits_after_pointer_failure(
    tmp_path: Path,
) -> None:
    ledger_path = tmp_path / "historical.sqlite"
    ledger, generation, rules = _ledger_with_completed_bootstrap(ledger_path)
    event = _strict_historical_event()
    telegram_state = tmp_path / "telegram_delivery.json"
    TelegramDelivery(telegram_state).deliver(
        trade_date="2026-08-03",
        run_id="old-run",
        message="<b>same report</b>",
        send=_telegram_ack,
        target_chat_id=TEST_CHAT_ID,
        provider_hmac_key=TEST_HMAC_KEY,
        report_sha256="report-sha",
        chat_hash=TEST_CHAT_HASH,
        canonical_reports_digest="digest-1",
    )
    calls: list[str] = []
    TelegramDelivery(telegram_state).deliver(
        trade_date="2026-08-03",
        run_id="new-run",
        message="<b>same report</b>",
        send=lambda text: calls.append(text),
        target_chat_id=TEST_CHAT_ID,
        provider_hmac_key=TEST_HMAC_KEY,
        report_sha256="report-sha",
        chat_hash=TEST_CHAT_HASH,
        canonical_reports_digest="digest-1",
    )
    assert calls == []
    ledger.propose(
        run_id="new-run",
        trade_date="2026-08-03",
        base_generation=generation,
        rules_fingerprint=rules,
        events=[event],
        coverage_passed=True,
    )
    delivery = _strict_delivery_summary(
        telegram_state,
        run_id="new-run",
        report_sha256="report-sha",
        chat_hash=TEST_CHAT_HASH,
        digest="digest-1",
    )
    runtime_root = tmp_path / "runtime"
    _write_failed_ledger_manifest(
        runtime_root,
        run_id="new-run",
        ledger_path=ledger_path,
        delivery=delivery,
    )
    manifest_path = runtime_root / "2026-08-03" / "new-run" / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["message_sha256"] = "report-sha"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    args = SimpleNamespace(
        telegram_bot_token="test-token",
        historical_ledger_enabled=True,
        historical_ledger_path=ledger_path,
        telegram_state_path=telegram_state,
        state_root=tmp_path,
        runtime_root=runtime_root,
    )
    recovered = supervisor._recover_historical_ledger_failures(args)
    # A durable receipt cannot promote a FAILED manifest.  The proposal is
    # held as uncertain until an operator/recovery path proves a terminal
    # SUCCEEDED manifest, so no history is fabricated from the sidecar alone.
    assert recovered and recovered[0]["status"] == "DELIVERY_UNCERTAIN"
    assert ledger.run("new-run")["terminal_status"] == "DELIVERY_UNCERTAIN"

def test_supervisor_recovery_rejects_unrelated_sent_receipt(
    tmp_path: Path,
) -> None:
    ledger_path = tmp_path / "historical.sqlite"
    ledger, generation, rules = _ledger_with_completed_bootstrap(ledger_path)
    event = _strict_historical_event()
    ledger.propose(
        run_id="unrelated-receipt",
        trade_date="2026-08-03",
        base_generation=generation,
        rules_fingerprint=rules,
        events=[event],
        coverage_passed=True,
    )
    telegram_state = tmp_path / "telegram_delivery.json"
    TelegramDelivery(telegram_state).deliver(
        trade_date="2026-08-03",
        run_id="unrelated-receipt",
        message="<b>other report</b>",
        send=_telegram_ack,
        target_chat_id=TEST_CHAT_ID,
        provider_hmac_key=TEST_HMAC_KEY,
        report_sha256="other-report",
        chat_hash=TEST_CHAT_HASH,
        canonical_reports_digest="other-digest",
    )
    receipt = next(iter(json.loads(telegram_state.read_text(encoding="utf-8"))["deliveries"].values()))
    runtime_root = tmp_path / "runtime"
    _write_failed_ledger_manifest(
        runtime_root,
        run_id="unrelated-receipt",
        ledger_path=ledger_path,
        delivery={
            **_strict_delivery_summary(
                telegram_state,
                run_id="unrelated-receipt",
                report_sha256="expected-report",
                chat_hash=TEST_CHAT_HASH,
                digest="expected-digest",
            ),
            "receipt_keys": [receipt["delivery_key"]],
        },
    )
    args = SimpleNamespace(
        telegram_bot_token="test-token",
        historical_ledger_enabled=True,
        historical_ledger_path=ledger_path,
        telegram_state_path=telegram_state,
        state_root=tmp_path,
        runtime_root=runtime_root,
    )
    recovered = supervisor._recover_historical_ledger_failures(args)
    assert recovered and recovered[0]["status"] == "DELIVERY_UNCERTAIN"
    assert ledger.run("unrelated-receipt")["terminal_status"] == "DELIVERY_UNCERTAIN"


def test_supervisor_recovery_commits_sent_receipt_from_completing_sidecar(
    tmp_path: Path,
) -> None:
    ledger_path = tmp_path / "historical.sqlite"
    ledger, generation, rules = _ledger_with_completed_bootstrap(ledger_path)
    event = _strict_historical_event()
    ledger.propose(
        run_id="crash-after-sent",
        trade_date="2026-08-03",
        base_generation=generation,
        rules_fingerprint=rules,
        events=[event],
        coverage_passed=True,
    )
    telegram_state = tmp_path / "telegram_delivery.json"
    TelegramDelivery(telegram_state).deliver(
        trade_date="2026-08-03",
        run_id="crash-after-sent",
        message="<b>report</b>",
        send=_telegram_ack,
        target_chat_id=TEST_CHAT_ID,
        provider_hmac_key=TEST_HMAC_KEY,
        report_sha256="report-sha",
        chat_hash=TEST_CHAT_HASH,
        canonical_reports_digest="digest-1",
    )
    delivery = _strict_delivery_summary(telegram_state, run_id="crash-after-sent")
    runtime_root = tmp_path / "runtime"
    run_dir = runtime_root / "2026-08-03" / "crash-after-sent"
    run_dir.mkdir(parents=True)
    report_root = tmp_path / "reports" / "2026-08-03"
    report_root.mkdir(parents=True)
    report_names = {
        "json": "daily_candidates.json",
        "csv": "daily_candidates.csv",
        "html": "daily_candidates.html",
        "summary": "scan_summary.json",
        "results": "scan_results.json",
        "failures": "scan_failures.csv",
    }
    artifacts = {}
    for key, name in report_names.items():
        path = report_root / name
        path.write_text("{}\n", encoding="utf-8")
        artifacts[key] = {
            "path": str(path),
            "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        }
    (run_dir / "manifest.json").write_text(
        json.dumps({
            "run_id": "crash-after-sent",
            "trade_date": "2026-08-03",
            "status": "COMPLETING",
            "message_sha256": "report-sha",
            "delivery": delivery,
            "artifacts": artifacts,
            "historical_ledger": {
                "state": "PROPOSED",
                "path": str(ledger_path),
                "run_id": "crash-after-sent",
                "trade_date": "2026-08-03",
                "kind": "a_share_daily_report",
            },
        }),
        encoding="utf-8",
    )
    (runtime_root / "latest_success.crash-after-sent.pending.json").write_text(
        json.dumps({
            "schema_version": "a_share_latest_success_v1",
            "trade_date": "2026-08-03",
            "run_id": "crash-after-sent",
            "manifest": str(run_dir / "manifest.json"),
            "artifacts": artifacts,
            "manifest_status": "COMPLETING",
            "publish_phase": "PENDING_PREPARED",
        }),
        encoding="utf-8",
    )
    (run_dir / "telegram_delivery_outcome.json").write_text(
        json.dumps({
            "schema_version": "a_share_telegram_delivery_outcome_v1",
            "state": "SENT",
            "run_id": "crash-after-sent",
            "trade_date": "2026-08-03",
            "delivery": delivery,
        }),
        encoding="utf-8",
    )
    args = SimpleNamespace(
        telegram_bot_token="test-token",
        historical_ledger_enabled=True,
        historical_ledger_path=ledger_path,
        telegram_state_path=telegram_state,
        state_root=tmp_path,
        runtime_root=runtime_root,
    )
    recovered = supervisor._recover_historical_ledger_failures(args)
    assert recovered and recovered[0]["status"] == "SUCCEEDED"
    assert ledger.run("crash-after-sent")["terminal_status"] == "SUCCEEDED"
    assert supervisor._recover_historical_ledger_failures(args) == []


def test_telegram_delivery_adopts_sent_receipt_without_resend(
    tmp_path: Path,
) -> None:
    state_path = tmp_path / "telegram_delivery.json"
    TelegramDelivery(state_path).deliver(
        trade_date="2026-08-03",
        run_id="old-run",
        message="<b>same report</b>",
        send=_telegram_ack,
        target_chat_id=TEST_CHAT_ID,
        provider_hmac_key=TEST_HMAC_KEY,
        report_sha256="report-sha",
        chat_hash=TEST_CHAT_HASH,
        canonical_reports_digest="digest-1",
    )
    calls: list[str] = []
    records = TelegramDelivery(state_path).deliver(
        trade_date="2026-08-03",
        run_id="new-run",
        message="<b>same report</b>",
        send=lambda text: calls.append(text),
        target_chat_id=TEST_CHAT_ID,
        provider_hmac_key=TEST_HMAC_KEY,
        report_sha256="report-sha",
        chat_hash=TEST_CHAT_HASH,
        canonical_reports_digest="digest-1",
    )
    assert calls == []
    assert records and records[0]["state"] == DeliveryState.SENT.value
    assert records[0]["run_id"] == "new-run"
    assert records[0]["adopted_from_run_id"] == "old-run"
    assert records[0]["adoption_reference"] == records[0]["delivery_key"]

def test_supervisor_recovery_abandons_deterministic_proposal_and_unblocks_retry(
    tmp_path: Path,
) -> None:
    ledger_path = tmp_path / "historical.sqlite"
    ledger, generation, rules = _ledger_with_completed_bootstrap(ledger_path)
    event = _strict_historical_event()
    ledger.propose(
        run_id="failed-deterministic",
        trade_date="2026-08-03",
        base_generation=generation,
        rules_fingerprint=rules,
        events=[event],
        coverage_passed=True,
    )
    runtime_root = tmp_path / "runtime"
    _write_failed_ledger_manifest(
        runtime_root,
        run_id="failed-deterministic",
        ledger_path=ledger_path,
        delivery={
            "enabled": False,
            "reason": "no_send",
            "run_id": "failed-deterministic",
            "trade_date": "2026-08-03",
            "kind": "a_share_daily_report",
        },
    )
    args = SimpleNamespace(
        telegram_bot_token="test-token",
        historical_ledger_enabled=True,
        historical_ledger_path=ledger_path,
        state_root=tmp_path,
        runtime_root=runtime_root,
        no_send=True,
        telegram_enabled=True,
    )
    recovered = supervisor._recover_historical_ledger_failures(args)
    assert recovered == [
        {"ok": True, "run_id": "failed-deterministic", "status": "ABANDONED"}
    ]
    assert ledger.run("failed-deterministic")["terminal_status"] == "ABANDONED"
    # Abandonment is explicit and append-only; the same DB generation can now
    # stage a replacement proposal without mutating the failed run.
    retry = ledger.propose(
        run_id="retry-after-abandon",
        trade_date="2026-08-03",
        base_generation=generation,
        rules_fingerprint=rules,
        events=[event],
        coverage_passed=True,
    )
    assert retry["status"] == "PROPOSED"
    audit = ledger.recovery_audit("failed-deterministic")
    assert audit[-1]["to_status"] == "ABANDONED"


def test_supervisor_recovery_never_abandons_delivery_uncertain_without_reconciliation(
    tmp_path: Path,
) -> None:
    ledger_path = tmp_path / "historical.sqlite"
    ledger, generation, rules = _ledger_with_completed_bootstrap(ledger_path)
    event = _strict_historical_event()
    ledger.propose(
        run_id="delivery-uncertain",
        trade_date="2026-08-03",
        base_generation=generation,
        rules_fingerprint=rules,
        events=[event],
        coverage_passed=True,
    )
    ledger.mark_delivery_uncertain(
        "delivery-uncertain",
        reason="telegram response lost after request",
    )
    runtime_root = tmp_path / "runtime"
    _write_failed_ledger_manifest(
        runtime_root,
        run_id="delivery-uncertain",
        ledger_path=ledger_path,
    )
    args = SimpleNamespace(
        telegram_bot_token="test-token",
        historical_ledger_enabled=True,
        historical_ledger_path=ledger_path,
        state_root=tmp_path,
        runtime_root=runtime_root,
    )
    # Supervisor recovery sees the failed manifest but the ledger's explicit
    # uncertain transition refuses to auto-abandon it.
    assert supervisor._recover_historical_ledger_failures(args) == []
    assert ledger.run("delivery-uncertain")["terminal_status"] == "DELIVERY_UNCERTAIN"
    with pytest.raises(Exception, match="already has a proposal"):
        ledger.propose(
            run_id="blocked-retry",
            trade_date="2026-08-03",
            base_generation=generation,
            rules_fingerprint=rules,
            events=[event],
            coverage_passed=True,
        )
    ledger.reconcile_delivery(
        "delivery-uncertain",
        delivered=False,
        reason="operator verified no outbound Telegram message",
    )
    retry = ledger.propose(
        run_id="retry-after-reconciliation",
        trade_date="2026-08-03",
        base_generation=generation,
        rules_fingerprint=rules,
        events=[event],
        coverage_passed=True,
    )
    assert retry["status"] == "PROPOSED"


def test_supervisor_recovery_failed_sent_receipt_stays_uncertain(
    tmp_path: Path,
) -> None:
    ledger_path = tmp_path / "historical.sqlite"
    ledger, generation, rules = _ledger_with_completed_bootstrap(ledger_path)
    event = _strict_historical_event()
    ledger.propose(
        run_id="sent-pointer-failure",
        trade_date="2026-08-03",
        base_generation=generation,
        rules_fingerprint=rules,
        events=[event],
        coverage_passed=True,
    )
    telegram_state = tmp_path / "telegram_delivery.json"
    TelegramDelivery(telegram_state).deliver(
        trade_date="2026-08-03",
        run_id="sent-pointer-failure",
        message="<b>report</b>",
        send=_telegram_ack,
        target_chat_id=TEST_CHAT_ID,
        provider_hmac_key=TEST_HMAC_KEY,
        report_sha256="report-sha",
        chat_hash=TEST_CHAT_HASH,
        canonical_reports_digest="digest-1",
    )
    receipt = next(iter(json.loads(telegram_state.read_text(encoding="utf-8")).get("deliveries", {}).values()))
    runtime_root = tmp_path / "runtime"
    run_dir = runtime_root / "2026-08-03" / "sent-pointer-failure"
    run_dir.mkdir(parents=True)
    (run_dir / "manifest.json").write_text(
        json.dumps(
            {
                "run_id": "sent-pointer-failure",
                "trade_date": "2026-08-03",
                "status": "FAILED",
                "message_sha256": "report-sha",
                "delivery": {
                    "enabled": True,
                    "chunk_count": 1,
                    "canonical_reports_digest": "digest-1",
                    "delivery_status": "SENT",
                    "trade_date": "2026-08-03",
                    "run_id": "sent-pointer-failure",
                    "kind": "a_share_daily_report",
                    "report_sha256": "report-sha",
                    "message_sha256": "report-sha",
                    "chat_hash": "chat-hash",
                    "receipt_keys": [receipt["delivery_key"]],
                    "receipt_chunks": [{
                        "delivery_key": receipt["delivery_key"],
                        "chunk_index": receipt["chunk_index"],
                        "chunk_sha256": receipt["chunk_sha256"],
                    }],
                },
                "historical_ledger": {
                    "state": "PROPOSED",
                    "path": str(ledger_path),
                    "run_id": "sent-pointer-failure",
                    "trade_date": "2026-08-03",
                    "kind": "a_share_daily_report",
                },
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    args = SimpleNamespace(
        historical_ledger_enabled=True,
        historical_ledger_path=ledger_path,
        telegram_state_path=telegram_state,
        state_root=tmp_path,
        runtime_root=runtime_root,
    )
    recovered = supervisor._recover_historical_ledger_failures(args)
    assert recovered and recovered[0]["status"] == "DELIVERY_UNCERTAIN"
    assert ledger.run("sent-pointer-failure")["terminal_status"] == "DELIVERY_UNCERTAIN"
    manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["status"] == "FAILED"


def test_supervisor_recovery_fails_closed_on_historical_ledger_path_mismatch(
    tmp_path: Path,
) -> None:
    runtime_root = tmp_path / "runtime"
    run_dir = runtime_root / "2026-08-03" / "wrong-path"
    run_dir.mkdir(parents=True)
    configured = tmp_path / "canonical.sqlite"
    (run_dir / "manifest.json").write_text(
        json.dumps(
            {
                "run_id": "wrong-path",
                "trade_date": "2026-08-03",
                "status": "FAILED",
                "historical_ledger": {
                    "state": "PROPOSED",
                    "path": str(tmp_path / "attacker.sqlite"),
                },
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    args = SimpleNamespace(
        historical_ledger_enabled=True,
        historical_ledger_path=configured,
        state_root=tmp_path,
        runtime_root=runtime_root,
    )
    assert supervisor._recover_historical_ledger_failures(args) == []


@pytest.mark.parametrize(
    "candidate",
    [
        {"bsp_code": "2B", "approved_lane": "historical_morphology"},
        {"bsp_code": "2S", "lane": "historical_morphology"},
        {"bsp_code": "2B", "historical_morphology": {"events": ["evt"]}},
    ],
)
def test_publish_lane_aliases_and_containers_cannot_replace_analysis_lane(candidate) -> None:
    with pytest.raises(Exception, match="explicit approved historical_morphology lane"):
        supervisor._validate_publish_candidate_lanes([candidate])


def test_empty_html_requires_writer_table_header_and_empty_row() -> None:
    assert not supervisor._html_matches_canonical_candidates("<html></html>", [])
    rendered = _build_html(
        trade_date="2026-07-31",
        scan={"counts": {}, "analysis_lane_counts": {}},
        candidates=[],
    )
    assert supervisor._html_matches_canonical_candidates(rendered, [])

    sell_start = rendered.index("<table>")
    sell_end = rendered.index("</table>", sell_start) + len("</table>")
    sell_table = rendered[sell_start:sell_end]
    assert not supervisor._html_matches_canonical_candidates(sell_table, [])
    assert not supervisor._html_matches_canonical_candidates(rendered + sell_table, [])

    empty_sell_row = '<tr><td colspan="10">本次没有符合条件的卖点。</td></tr>'
    forged_sell_row = "<tr><td>伪造卖点</td>" + "<td></td>" * 9 + "</tr>"
    forged = rendered.replace(
        empty_sell_row,
        empty_sell_row + forged_sell_row,
        1,
    )
    assert forged != rendered
    assert not supervisor._html_matches_canonical_candidates(forged, [])


def test_current_lane_under_historical_parent_cannot_be_suppressed() -> None:
    findings = supervisor._contains_disabled_causal_claim(
        {
            "historical_morphology": {
                "event": {"bsp_code": "2B", "analysis_lane": "current"},
            }
        }
    )
    assert findings


def _saved_sell_signal(
    *,
    symbol: str = "sh.688093",
    bsp_code: str = "3S",
    analysis_lane: str = "current",
) -> dict[str, object]:
    return {
        "symbol": symbol,
        "name": "福昕软件",
        "side": "sell",
        "side_label": "卖出",
        "bsp_code": bsp_code,
        "bsp_label": "三卖" if bsp_code == "3S" else "二卖",
        "analysis_lane": analysis_lane,
        "analysis_state": "CONFIRMED",
        "signal_time": "2026-10-21 10:05:00",
        "confirmation_time": "2026-10-21 10:10:00",
        "signal_price": 20.22,
        "fractal_confirmation_time": "2026-10-21 10:10:00",
        "event_time": "2026-10-21 09:55:00",
        "event_price": 20.31,
        "current_price": 20.18,
        "invalidation": {"price": 20.45, "rule": "saved-sample"},
    }


def _write_sell_report_fixture(
    tmp_path: Path,
    sell_signals: list[dict[str, object]],
) -> tuple[dict[str, object], Path, dict[str, str]]:
    trade_date = "2026-10-21"
    files = write_daily_reports(
        scan={
            "publishable": True,
            "candidates": [],
            "sell_signals": sell_signals,
            "results": [],
            "counts": {},
            "analysis_lane_counts": {},
            "coverage": {
                "causal_observer_capability": "disabled",
                "causal_observer_ready": False,
                "current_second_class_publishable": False,
                "causal_online_outbox_count": 0,
            },
        },
        output_dir=tmp_path / "output",
        trade_date=trade_date,
    )
    output_dir = Path(files["json"]).parent
    child: dict[str, object] = {
        "run_id": "saved-sell-run",
        "trade_date": trade_date,
        "files": {
            key: files[key]
            for key in supervisor.REQUIRED_REPORT_KEYS
        },
    }
    return child, output_dir, files


def test_nonempty_sell_summary_passes_both_parent_report_gates(tmp_path: Path) -> None:
    sell = _saved_sell_signal()
    child, output_dir, _files = _write_sell_report_fixture(tmp_path, [sell])

    artifacts = supervisor._validate_reports(
        child,
        run_dir=tmp_path / "runtime",
        trade_date="2026-10-21",
        run_id="saved-sell-run",
        output_dir=output_dir,
    )
    parsed = supervisor._validate_disabled_causal_reports(
        artifacts=artifacts,
        coverage={
            "causal_observer_capability": "disabled",
            "causal_observer_ready": False,
            "current_second_class_publishable": False,
            "causal_online_outbox_count": 0,
        },
    )

    assert parsed["json"]["sell_signals"] == [sell]


@pytest.mark.parametrize("invalid_sell_signals", [None, "not-a-list", ["not-an-object"]])
def test_sell_summary_json_shape_fails_closed_in_both_parent_gates(
    tmp_path: Path,
    invalid_sell_signals: object,
) -> None:
    child, output_dir, files = _write_sell_report_fixture(tmp_path, [])
    report_path = Path(files["json"])
    report = json.loads(report_path.read_text(encoding="utf-8"))
    report["sell_signals"] = invalid_sell_signals
    report_path.write_text(json.dumps(report, ensure_ascii=False), encoding="utf-8")

    with pytest.raises(Exception, match="sell_signals must be a list|sell_signals must contain objects"):
        supervisor._validate_reports(
            child,
            run_dir=tmp_path / "runtime",
            trade_date="2026-10-21",
            run_id="saved-sell-run",
            output_dir=output_dir,
        )
    artifacts = {
        key: {"path": files[key]}
        for key in supervisor.REQUIRED_REPORT_KEYS
    }
    with pytest.raises(Exception, match="sell_signals must be a list|sell_signals must contain objects"):
        supervisor._validate_disabled_causal_reports(
            artifacts=artifacts,
            coverage={},
        )


def test_nonempty_sell_html_rejects_tamper_missing_extra_and_reorder(tmp_path: Path) -> None:
    first = _saved_sell_signal()
    second = _saved_sell_signal(symbol="sh.600118")
    second.update({"name": "中国卫星", "signal_price": 58.55, "event_price": 59.01})
    _child, _output_dir, files = _write_sell_report_fixture(tmp_path, [first, second])
    rendered = Path(files["html"]).read_text(encoding="utf-8")
    assert supervisor._html_matches_canonical_candidates(
        rendered,
        [],
        sell_signals=[first, second],
    )

    first_body_start = rendered.index("<tbody>") + len("<tbody>")
    first_body_end = rendered.index("</tbody>", first_body_start)
    rows = rendered[first_body_start:first_body_end]
    first_row_end = rows.index("</tr>") + len("</tr>")
    first_row, second_row = rows[:first_row_end], rows[first_row_end:]
    variants = [
        rendered.replace("20.31", "999.0", 1),
        rendered[:first_body_start] + second_row + rendered[first_body_end:],
        rendered[:first_body_start] + first_row + first_row + second_row + rendered[first_body_end:],
        rendered[:first_body_start] + second_row + first_row + rendered[first_body_end:],
    ]
    assert all(
        not supervisor._html_matches_canonical_candidates(
            variant,
            [],
            sell_signals=[first, second],
        )
        for variant in variants
    )


def test_sell_2s_keeps_existing_historical_lane_gate(tmp_path: Path) -> None:
    current = _saved_sell_signal(bsp_code="2S", analysis_lane="current")
    child, output_dir, _files = _write_sell_report_fixture(tmp_path / "current", [current])
    with pytest.raises(Exception, match="approved historical_morphology lane"):
        supervisor._validate_reports(
            child,
            run_dir=tmp_path / "runtime-current",
            trade_date="2026-10-21",
            run_id="saved-sell-run",
            output_dir=output_dir,
        )

    historical = _saved_sell_signal(
        bsp_code="2S",
        analysis_lane="historical_morphology",
    )
    child, output_dir, _files = _write_sell_report_fixture(tmp_path / "historical", [historical])
    artifacts = supervisor._validate_reports(
        child,
        run_dir=tmp_path / "runtime-historical",
        trade_date="2026-10-21",
        run_id="saved-sell-run",
        output_dir=output_dir,
    )
    supervisor._validate_disabled_causal_reports(
        artifacts=artifacts,
        coverage={},
    )
